"""El EPUB se escribe a mano, así que hay que comprobar la estructura entera.

Los dos detalles que más caro salen si se rompen: el `mimetype` sin comprimir
al principio del zip, y la portada declarada también a la manera de EPUB 2,
que es la que lee el conversor de Amazon.
"""

import re
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO

import pytest

from web2kindle import epub
from web2kindle.images import Image

OPF = "{http://www.idpf.org/2007/opf}"


def libro(**kwargs) -> zipfile.ZipFile:
    capitulo = epub.Chapter(
        title="Un artículo",
        html="<p>Cuerpo del artículo.</p>",
        author="Autora",
        site="El Medio",
        date="1 de enero de 2020",
        url="https://e.org/a",
    )
    kwargs.setdefault("title", "Un artículo")
    datos = epub.build([kwargs.pop("chapter", capitulo)], **kwargs)
    return zipfile.ZipFile(BytesIO(datos))


def test_mimetype_primero_y_sin_comprimir():
    entradas = libro().infolist()
    assert entradas[0].filename == "mimetype"
    assert entradas[0].compress_type == zipfile.ZIP_STORED


def test_mimetype_es_el_que_toca():
    assert libro().read("mimetype") == b"application/epub+zip"


@pytest.mark.parametrize(
    "nombre",
    ["META-INF/container.xml", "OEBPS/content.opf", "OEBPS/nav.xhtml",
     "OEBPS/toc.ncx", "OEBPS/art-001.xhtml"],
)
def test_todo_el_xml_esta_bien_formado(nombre):
    ET.fromstring(libro().read(nombre))


def test_la_portada_se_declara_de_las_dos_maneras():
    zf = libro(cover=b"\xff\xd8\xff\xe0falso")
    opf = zf.read("OEBPS/content.opf").decode()
    assert 'properties="cover-image"' in opf          # EPUB 3
    assert '<meta name="cover" content="cover-image"/>' in opf   # EPUB 2, Amazon
    assert "OEBPS/cover.jpg" in zf.namelist()
    assert "OEBPS/cover.xhtml" in zf.namelist()


def test_sin_portada_no_hay_ni_pagina_ni_declaracion():
    zf = libro()
    assert "OEBPS/cover.jpg" not in zf.namelist()
    assert 'name="cover"' not in zf.read("OEBPS/content.opf").decode()


def test_los_metadatos_llegan_al_opf():
    raiz = ET.fromstring(libro(author="Autora", language="es").read("OEBPS/content.opf"))
    dc = "{http://purl.org/dc/elements/1.1/}"
    assert raiz.find(f".//{dc}title").text == "Un artículo"
    assert raiz.find(f".//{dc}creator").text == "Autora"
    assert raiz.find(f".//{dc}language").text == "es"


def test_las_imagenes_entran_en_el_zip_y_en_el_manifiesto():
    capitulo = epub.Chapter(
        title="Con foto",
        html='<p><img src="img-abc.jpg" alt=""/></p>',
        images=[Image(name="img-abc.jpg", data=b"\xff\xd8\xff", media_type="image/jpeg")],
    )
    zf = libro(chapter=capitulo, title="Con foto")
    assert "OEBPS/img-abc.jpg" in zf.namelist()
    assert 'href="img-abc.jpg"' in zf.read("OEBPS/content.opf").decode()


def test_la_misma_imagen_en_dos_capitulos_viaja_una_vez():
    foto = Image(name="img-abc.jpg", data=b"\xff\xd8\xff", media_type="image/jpeg")
    capitulos = [
        epub.Chapter(title=f"Uno {n}", html='<p><img src="img-abc.jpg"/></p>', images=[foto])
        for n in (1, 2)
    ]
    zf = zipfile.ZipFile(BytesIO(epub.build(capitulos, title="Volumen")))
    assert zf.namelist().count("OEBPS/img-abc.jpg") == 1


def test_el_titulo_repetido_no_sale_dos_veces():
    capitulo = epub.Chapter(title="Un artículo", html="<h1>Un artículo</h1><p>t</p>")
    pagina = libro(chapter=capitulo).read("OEBPS/art-001.xhtml").decode()
    assert pagina.count("<h1>Un artículo</h1>") == 1


def test_el_html_roto_no_rompe_el_xml():
    capitulo = epub.Chapter(title="Roto", html="<p>sin cerrar <strong>nada & todo")
    ET.fromstring(libro(chapter=capitulo, title="Roto").read("OEBPS/art-001.xhtml"))


def test_sin_capitulos_no_hay_libro():
    with pytest.raises(ValueError):
        epub.build([], title="Nada")


def _bloque(css: str, selector: str) -> str:
    """El cuerpo de una regla, sin comentarios."""
    limpio = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    match = re.search(rf"(?:^|}}|\n)\s*{re.escape(selector)}\s*{{([^}}]*)}}", limpio)
    assert match, f"no hay regla para {selector}"
    return match.group(1)


@pytest.mark.parametrize("propiedad", ["font-family", "font-size", "text-align"])
def test_el_cuerpo_no_fija_la_tipografia(propiedad):
    """Es el motivo de toda la reescritura.

    En cuanto el EPUB declara la tipografía del cuerpo, el Kindle lo toma por
    «fuente del editor» y el menú Aa deja de mandar sobre el texto.
    """
    assert propiedad not in _bloque(epub.default_css(), "body")


def test_sin_fuentes_incrustadas_ni_medidas_absolutas():
    css = re.sub(r"/\*.*?\*/", "", epub.default_css(), flags=re.DOTALL)
    assert "@font-face" not in css
    assert not re.search(r"font-size:\s*[\d.]+(px|pt)", css)


def test_las_medidas_de_los_titulares_son_relativas():
    """En `em` escalan con el ajuste del lector; en píxeles, no."""
    css = re.sub(r"/\*.*?\*/", "", epub.default_css(), flags=re.DOTALL)
    for tamano in re.findall(r"font-size:\s*([^;]+);", css):
        assert tamano.strip().endswith("em"), tamano


def test_justify_solo_cuando_se_pide():
    assert "justify" not in re.sub(r"/\*.*?\*/", "", epub.default_css(), flags=re.DOTALL)
    assert "text-align: justify" in epub.default_css(justify=True)


def test_identificador_determinista_por_contenido():
    def ident(**kwargs):
        opf = libro(**kwargs).read("OEBPS/content.opf").decode()
        return re.search(r"<dc:identifier[^>]*>([^<]+)</dc:identifier>", opf).group(1)

    assert ident() == ident()
    capitulo = epub.Chapter(title="Otro", html="<p>distinto</p>", url="https://e.org/b")
    assert ident(chapter=capitulo, title="Otro") != ident()


def test_slugify():
    assert epub.slugify("Tinta electrónica: ¿qué es?") == "tinta-electronica-que-es"
    assert epub.slugify("") == "articulo"
    assert epub.slugify("···") == "articulo"
    assert len(epub.slugify("x" * 200)) <= 70
