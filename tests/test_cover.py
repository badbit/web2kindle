"""La portada: un JPEG legible en tinta electrónica, sin depender de Calibre."""

from io import BytesIO

import pytest
from PIL import Image

from web2kindle import cover


def abrir(datos: bytes) -> Image.Image:
    return Image.open(BytesIO(datos))


def test_devuelve_un_jpeg_del_tamano_pedido():
    imagen = abrir(cover.render("Un título", author="Autora", source="e.org", date="hoy"))
    assert imagen.format == "JPEG"
    assert imagen.size == cover.SIZE


def test_se_puede_pedir_otro_tamano():
    assert abrir(cover.render("Título", size=(600, 800))).size == (600, 800)


@pytest.mark.parametrize(
    "titulo",
    [
        "Corto",
        "Tinta electrónica",
        "What the legendary Bell Labs can teach us about innovation",
        "Un título absurdamente largo " * 8,
        "Palabraquenocabeenunalineanidepersonanideningunamanera",
        "Ñandúes, açaí y 中文 mezclados",
    ],
)
def test_cualquier_titulo_cabe(titulo):
    """El ajuste de cuerpo tiene que resolver desde una palabra hasta un párrafo."""
    imagen = abrir(cover.render(titulo, author="Autora", source="e.org", date="1 de enero"))
    assert imagen.size == cover.SIZE


def test_sin_datos_opcionales_sigue_saliendo():
    assert abrir(cover.render("Solo el título")).size == cover.SIZE


def test_es_papel_claro_con_tinta_oscura():
    """En e-ink un fondo de color sale gris sucio y gasta un refresco entero."""
    imagen = abrir(cover.render("Título", source="e.org")).convert("RGB")
    esquina = imagen.getpixel((5, 5))
    assert min(esquina) > 200                       # papel
    grises = imagen.convert("L").tobytes()
    assert min(grises) < 60                         # hay tinta de verdad


def test_la_portada_no_es_gris_uniforme():
    """Un fallo de fuentes podría devolver un rectángulo vacío y nadie lo notaría."""
    imagen = abrir(cover.render("Título con texto", author="Autora")).convert("L")
    assert len(set(imagen.tobytes())) > 8
