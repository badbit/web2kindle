"""Las imágenes entran reescaladas y con un tipo MIME de verdad.

La versión anterior necesitaba un script aparte para arreglar los recursos que
percollate guardaba con extensión `.image` y un MIME inválido. Aquí se
reescriben todas con Pillow, así que el problema no puede volver.
"""

import base64
from io import BytesIO

from PIL import Image as PILImage

from web2kindle import images


def data_uri(size=(800, 600), mode="RGB", fmt="PNG") -> str:
    buf = BytesIO()
    imagen = PILImage.new(mode, size, (200, 120, 60) if mode == "RGB" else (200, 120, 60, 255))
    imagen.save(buf, fmt)
    tipo = "png" if fmt == "PNG" else "jpeg"
    return f"data:image/{tipo};base64," + base64.b64encode(buf.getvalue()).decode()


def test_la_imagen_se_incrusta_y_el_src_apunta_dentro_del_epub():
    html, fotos = images.embed(f'<p><img src="{data_uri()}" alt="x"/></p>')
    assert len(fotos) == 1
    assert fotos[0].name in html
    assert "data:image" not in html
    assert fotos[0].media_type in ("image/jpeg", "image/png")


def test_se_reduce_al_ancho_maximo():
    _, fotos = images.embed(f'<img src="{data_uri((2400, 1200))}"/>', max_width=600)
    assert PILImage.open(BytesIO(fotos[0].data)).width == 600


def test_no_se_agranda_una_imagen_pequena():
    _, fotos = images.embed(f'<img src="{data_uri((300, 200))}"/>', max_width=1200)
    assert PILImage.open(BytesIO(fotos[0].data)).width == 300


def test_los_iconos_diminutos_se_descartan():
    html, fotos = images.embed(f'<p>t</p><img src="{data_uri((16, 16))}"/>')
    assert fotos == []
    assert "<img" not in html


def test_la_transparencia_obliga_a_png():
    _, fotos = images.embed(f'<img src="{data_uri(mode="RGBA")}"/>')
    assert fotos[0].media_type == "image/png"


def test_sin_transparencia_sale_jpeg():
    _, fotos = images.embed(f'<img src="{data_uri()}"/>')
    assert fotos[0].media_type == "image/jpeg"


def test_la_misma_imagen_dos_veces_es_un_solo_recurso():
    uri = data_uri()
    _, fotos = images.embed(f'<img src="{uri}"/><img src="{uri}"/>')
    assert len({f.name for f in fotos}) == 1


def test_en_escala_de_grises_pesa_menos():
    uri = data_uri()
    _, color = images.embed(f'<img src="{uri}"/>')
    _, gris = images.embed(f'<img src="{uri}"/>', grayscale=True)
    assert gris[0].size < color[0].size


def test_una_imagen_que_no_se_puede_leer_se_cae_sola():
    """Mejor un artículo sin una foto que un EPUB que el lector rechaza."""
    html, fotos = images.embed('<p>texto</p><img src="data:image/png;base64,bm8="/>')
    assert fotos == []
    assert "<img" not in html
    assert "texto" in html


def test_la_figura_que_se_queda_vacia_se_va():
    html, _ = images.embed('<figure><img src="data:image/png;base64,bm8="/></figure><p>t</p>')
    assert "figure" not in html


def test_bomba_de_pixeles_se_rechaza_sin_cargarla():
    """Una PNG diminuta que declara 100000×100000 no debe llegar a `.load()`."""
    import struct
    import zlib

    def chunk(tipo, datos):
        return (struct.pack(">I", len(datos)) + tipo + datos
                + struct.pack(">I", zlib.crc32(tipo + datos) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", 100000, 100000, 8, 2, 0, 0, 0)
    raw = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")
    assert images._process(raw, "https://e.org/x.png", max_width=1200, grayscale=False) is None
