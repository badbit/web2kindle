"""Metadatos: título sin el nombre del medio pegado y fecha que no mienta."""

from datetime import date

import pytest

from web2kindle import extract as extract_mod
from web2kindle.config import Config as _Config
from web2kindle.extract import Article, _declared_date, _parse_date, _strip_site_suffix, domain_of
from web2kindle.net import UnsafeURLError


@pytest.mark.parametrize(
    ("titulo", "sitio", "dominio", "esperado"),
    [
        # El `<title>` y la ficha del sitio casi nunca dicen lo mismo.
        ("Tinta electrónica - Wikipedia, la enciclopedia libre", "Wikipedia",
         "es.wikipedia.org", "Tinta electrónica"),
        ("Cómo funciona el papel electrónico | Xataka", "", "www.xataka.com",
         "Cómo funciona el papel electrónico"),
        ("Un titular cualquiera · El Diario", "elDiario.es", "www.eldiario.es",
         "Un titular cualquiera"),
        # Y aquí el guion es del titular: recortarlo sería destrozarlo.
        ("Bell Labs - una historia de la innovación", "El País", "elpais.com",
         "Bell Labs - una historia de la innovación"),
        ("Algo muy interesante - Especial de verano", "", "es.example.com",
         "Algo muy interesante - Especial de verano"),
        # Sin cola que quitar.
        ("What the legendary Bell Labs can teach us", "MSN", "www.msn.com",
         "What the legendary Bell Labs can teach us"),
    ],
)
def test_cola_del_medio(titulo, sitio, dominio, esperado):
    assert _strip_site_suffix(titulo, sitio, dominio) == esperado


def test_no_deja_el_titulo_en_nada():
    corto = "Hola - Wikipedia"
    assert _strip_site_suffix(corto, "Wikipedia", "wikipedia.org") == corto


def test_fecha_iso():
    assert _parse_date("2005-10-28T12:00:00Z") == "2005-10-28"


def test_fecha_en_marca_de_tiempo_unix():
    """MSN publica `article:published_time` en segundos; htmldate no lo entiende."""
    assert _parse_date("1774713600") == "2026-03-28"
    assert _parse_date("1774713600000") == "2026-03-28"


def test_numeros_que_no_son_fechas():
    assert _parse_date("42") == ""
    assert _parse_date("99999999999999") == ""
    assert _parse_date("ayer") == ""


def test_fecha_declarada_en_la_pagina():
    pagina = '<meta property="article:published_time" content="1774713600">'
    assert _declared_date(pagina) == "2026-03-28"
    json_ld = '<script>{"datePublished": "2020-01-02T00:00:00"}</script>'
    assert _declared_date(json_ld) == "2020-01-02"
    assert _declared_date("<p>nada</p>") == ""


def test_sin_fecha_no_se_inventa_ninguna():
    """Poner la de hoy la haría pasar por fecha de publicación."""
    assert Article(url="https://e.org/a").display_date() == ""
    con_fecha = Article(url="https://e.org/a", date="2005-10-28")
    assert con_fecha.display_date() == "28 de octubre de 2005"


def test_el_autor_cae_al_sitio_y_luego_al_dominio():
    assert Article(url="https://e.org/a", site="El Medio").display_author() == "El Medio"
    assert Article(url="https://e.org/a").display_author() == "e.org"


def test_dominio():
    assert domain_of("https://www.example.org/a/b?c=1") == "example.org"


def test_fecha_de_hoy_no_se_toma_por_buena_si_la_pagina_declara_otra():
    hoy = date.today().isoformat()
    assert _parse_date(hoy) == hoy


# ---------------------------------------------------------------- descargas
class _Respuesta:
    def __init__(self, datos=b"<html></html>", headers=None):
        self._datos, self._pos = datos, 0
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        if self._pos >= len(self._datos):
            return b""
        trozo = self._datos[self._pos:self._pos + (n if n > 0 else len(self._datos))]
        self._pos += len(trozo)
        return trozo

    def geturl(self):
        return "https://e.org/a"


def test_gzip_corrupto_es_extract_error(monkeypatch):
    monkeypatch.setattr(
        "web2kindle.net.open_url",
        lambda *a, **k: _Respuesta(
            b"esto no es gzip", {"Content-Encoding": "gzip", "Content-Type": "text/html"}
        ),
    )
    with pytest.raises(extract_mod.ExtractError):
        extract_mod.fetch("https://e.org/a", _Config())


def test_descarga_enorme_se_corta(monkeypatch):
    monkeypatch.setattr(
        "web2kindle.net.open_url",
        lambda *a, **k: _Respuesta(b"x" * (extract_mod.MAX_PAGE_BYTES + 10)),
    )
    with pytest.raises(extract_mod.ExtractError, match="supera"):
        extract_mod.fetch("https://e.org/a", _Config())


def test_url_bloqueada_es_extract_error(monkeypatch):
    def bloquea(*a, **k):
        raise UnsafeURLError("privado")

    monkeypatch.setattr("web2kindle.net.open_url", bloquea)
    with pytest.raises(extract_mod.ExtractError):
        extract_mod.fetch("https://e.org/a", _Config())


def test_si_falla_la_descarga_se_intenta_el_navegador(monkeypatch):
    def sin_red(url, cfg):
        raise extract_mod.ExtractError("403")

    texto = "<p>" + ("Una frase del artículo. " * 120) + "</p>"
    html = f"<html><head><title>Titular</title></head><body>{texto}</body></html>"
    monkeypatch.setattr(extract_mod, "fetch", sin_red)
    monkeypatch.setattr(extract_mod.browser, "render", lambda *a, **k: html)
    articulo = extract_mod.extract_article("https://e.org/a", _Config())
    assert articulo.method == "navegador"
    assert articulo.chars > 200


# ------------------------------------------------------------ ficheros locales
def test_markdown_local_con_front_matter(tmp_path):
    ruta = tmp_path / "mi-nota.md"
    ruta.write_text(
        "---\ntitle: Nota importante\nauthor: Yo Mismo\ndate: 2026-01-02\n---\n"
        "# Otro título\n\nUn párrafo con **negrita** y un [enlace](https://e.org/x).\n\n"
        "- uno\n- dos\n",
        encoding="utf-8",
    )
    articulo = extract_mod.article_from_file(ruta, _Config())
    assert articulo.title == "Nota importante"
    assert articulo.author == "Yo Mismo"
    assert articulo.display_date() == "2 de enero de 2026"
    assert "<strong>negrita</strong>" in articulo.html
    assert "<li>dos</li>" in articulo.html
    assert articulo.method == "fichero"


def test_markdown_titulo_del_primer_encabezado_y_enlace_file(tmp_path):
    ruta = tmp_path / "sin-front.md"
    ruta.write_text("# Mi titular\n\nTexto y [local](otro.md) aquí.\n", encoding="utf-8")
    articulo = extract_mod.article_from_file(ruta, _Config())
    assert articulo.title == "Mi titular"
    assert "file://" not in articulo.html          # el enlace local no vale en el EPUB
    assert "local" in articulo.html or "otro" in articulo.html


def test_html_local_y_txt(tmp_path):
    pagina = tmp_path / "pagina.html"
    cuerpo = "<p>" + ("Contenido de la página guardada. " * 30) + "</p>"
    pagina.write_text(
        f"<html><head><title>Página guardada</title></head><body>{cuerpo}</body></html>",
        encoding="utf-8",
    )
    articulo = extract_mod.article_from_file(pagina, _Config())
    assert "Contenido de la página guardada" in articulo.html
    assert articulo.title == "Página guardada"

    nota = tmp_path / "nota-corta.txt"
    nota.write_text("Primera línea.\n\nSegunda parte corta.\n", encoding="utf-8")
    articulo = extract_mod.article_from_file(nota, _Config())
    assert articulo.title == "nota corta"
    assert articulo.html.count("<p>") == 2


def test_fichero_no_soportado_y_vacio(tmp_path):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4 falso")
    with pytest.raises(extract_mod.ExtractError, match="no soportado"):
        extract_mod.article_from_file(pdf, _Config())
    vacio = tmp_path / "vacio.md"
    vacio.write_text("   \n", encoding="utf-8")
    with pytest.raises(extract_mod.ExtractError):
        extract_mod.article_from_file(vacio, _Config())


def _crear_epub(ruta, titulo="Libro de prueba"):
    import zipfile

    with zipfile.ZipFile(ruta, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip",
                    compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{titulo}</dc:title><dc:creator>Una Autora</dc:creator>"
            "<dc:language>es</dc:language></metadata></package>",
        )
    return ruta.read_bytes()


def test_metadatos_epub_y_validacion(tmp_path):
    ruta = tmp_path / "libro.epub"
    datos = _crear_epub(ruta)
    meta = extract_mod.read_epub_metadata(ruta)
    assert meta == {"title": "Libro de prueba", "author": "Una Autora", "language": "es"}

    from web2kindle import pipeline

    libro = pipeline.build([str(ruta)], _Config())
    assert libro.data == datos                    # tal cual, sin reconstruir
    assert libro.title == "Libro de prueba"
    assert libro.filename == "libro.epub"

    with pytest.raises(ValueError, match="no se puede mezclar"):
        pipeline.build([str(ruta), str(ruta)], _Config())

    malo = tmp_path / "malo.epub"
    malo.write_bytes(b"esto no es un zip")
    with pytest.raises(extract_mod.ExtractError):
        extract_mod.read_epub_metadata(malo)


def test_imagen_local_relativa_se_incrusta(tmp_path):
    from PIL import Image as PILImage

    PILImage.new("RGB", (120, 90), (10, 20, 30)).save(tmp_path / "foto.jpg")
    ruta = tmp_path / "con-foto.md"
    ruta.write_text("# Con foto\n\n![Una foto](foto.jpg)\n\nTexto.\n", encoding="utf-8")
    from web2kindle import images

    articulo = extract_mod.article_from_file(ruta, _Config())
    html, fotos = images.embed(articulo.html, base_url=articulo.url)
    assert len(fotos) == 1 and fotos[0].name in html
