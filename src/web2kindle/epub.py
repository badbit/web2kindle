"""Escribe el EPUB 3 a mano, con `zipfile` y cuatro plantillas.

Un EPUB de un artículo es un zip con siete ficheros contados, así que traer una
biblioteca entera para esto sale caro: se paga en dependencias y se pierde el
control sobre el resultado, que es justo lo que aquí interesa cuidar.

Detalles del formato que no son evidentes y que rompen el libro si se olvidan:

* `mimetype` tiene que ser **la primera entrada del zip y sin comprimir**. Es la
  firma por la que un lector reconoce el paquete antes de abrirlo entero.
* La portada se declara **dos veces**: con `properties="cover-image"` (EPUB 3) y
  con `<meta name="cover">` (EPUB 2). El conversor de Amazon mira la segunda, y
  sin ella el Kindle vuelve a inventarse la miniatura.
* Se escribe también `toc.ncx`, que EPUB 3 dio por obsoleto. Los Kindle
  antiguos y bastantes lectores baratos siguen leyendo solo esa tabla.
* Todo cuelga plano de `OEBPS/`: como no hay subcarpetas, el nombre del fichero
  *es* la ruta relativa y no hay ningún `../` que corregir.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import resources
from io import BytesIO
from xml.sax.saxutils import escape, quoteattr

from . import clean
from .images import Image

OEBPS = "OEBPS"
CSS_NAME = "style.css"
COVER_IMAGE = "cover.jpg"
COVER_PAGE = "cover.xhtml"


@dataclass(slots=True)
class Chapter:
    """Un artículo dentro del libro."""

    title: str
    html: str                          # fragmento ya limpio
    author: str = ""
    site: str = ""
    date: str = ""
    url: str = ""
    images: list[Image] = field(default_factory=list)

    def meta_line(self) -> str:
        """Autor · medio · fecha, sin separadores huérfanos."""
        partes = [p for p in (self.author, self.site, self.date) if p]
        # El medio se repite si el autor ya es el medio.
        if len(partes) > 1 and partes[0].casefold() == partes[1].casefold():
            partes.pop(1)
        return " · ".join(partes)


def default_css(*, justify: bool = False) -> str:
    css = resources.files("web2kindle.assets").joinpath("kindle.css").read_text(encoding="utf-8")
    if justify:
        css += (
            "\n/* JUSTIFY=1 en la configuración: se impone la justificación. */\n"
            "p, li, blockquote {\n"
            "  text-align: justify;\n"
            "  -webkit-hyphens: auto;\n"
            "  hyphens: auto;\n"
            "}\n"
        )
    return css


def build(
    chapters: list[Chapter],
    *,
    title: str,
    author: str = "",
    language: str = "es",
    css: str = "",
    cover: bytes | None = None,
    source_url: str = "",
    description: str = "",
    identifier: str = "",
) -> bytes:
    """Monta el EPUB completo en memoria y devuelve sus bytes."""
    if not chapters:
        raise ValueError("No hay ningún capítulo que empaquetar")

    css = css or default_css()
    language = language or "es"
    if not identifier:
        # Determinista por contenido: reenviar el mismo artículo no crea un
        # libro nuevo en el Kindle, y uno distinto sí.
        huella = hashlib.sha256()
        huella.update((source_url or title).encode("utf-8", "replace"))
        for chapter in chapters:
            huella.update(b"\0")
            huella.update((chapter.url or chapter.title).encode("utf-8", "replace"))
            huella.update(b"\0")
            huella.update((chapter.html or "").encode("utf-8", "replace"))
        identifier = f"urn:uuid:{uuid.UUID(hex=huella.hexdigest()[:32])}"
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # --- ficheros de contenido ---------------------------------------------
    paginas: list[tuple[str, str]] = []            # (nombre, título) en orden de lectura
    documentos: dict[str, bytes] = {}
    for numero, chapter in enumerate(chapters, start=1):
        nombre = f"art-{numero:03d}.xhtml"
        documentos[nombre] = _chapter_xhtml(chapter, language=language).encode("utf-8")
        paginas.append((nombre, chapter.title or f"Artículo {numero}"))

    # Las imágenes se deduplican por nombre: la misma foto en dos capítulos de
    # un volumen no tiene por qué viajar dos veces.
    imagenes: dict[str, Image] = {}
    for chapter in chapters:
        for imagen in chapter.images:
            imagenes.setdefault(imagen.name, imagen)

    # --- el zip -------------------------------------------------------------
    import zipfile

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        # Primera entrada y sin comprimir: es la firma del formato.
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        zf.writestr(info, b"application/epub+zip")

        zf.writestr("META-INF/container.xml", _CONTAINER_XML)
        zf.writestr(f"{OEBPS}/{CSS_NAME}", css)

        if cover:
            zf.writestr(f"{OEBPS}/{COVER_IMAGE}", cover)
            zf.writestr(f"{OEBPS}/{COVER_PAGE}", _cover_xhtml(title, language=language))

        for nombre, data in documentos.items():
            zf.writestr(f"{OEBPS}/{nombre}", data)
        for imagen in imagenes.values():
            zf.writestr(f"{OEBPS}/{imagen.name}", imagen.data)

        zf.writestr(
            f"{OEBPS}/nav.xhtml", _nav_xhtml(title, paginas, language=language, cover=bool(cover))
        )
        zf.writestr(f"{OEBPS}/toc.ncx", _toc_ncx(title, paginas, identifier=identifier))
        zf.writestr(
            f"{OEBPS}/content.opf",
            _opf(
                title=title,
                author=author,
                language=language,
                identifier=identifier,
                modified=modified,
                pages=paginas,
                images=list(imagenes.values()),
                cover=bool(cover),
                source_url=source_url,
                description=description,
            ),
        )
    return buf.getvalue()


# ------------------------------------------------------------------ plantillas
_CONTAINER_XML = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def _chapter_xhtml(chapter: Chapter, *, language: str) -> str:
    titulo = escape(chapter.title or "Artículo")
    meta = escape(chapter.meta_line())
    cuerpo = _xml_safe(clean.drop_leading_heading(chapter.html, chapter.title))
    fuente = ""
    if chapter.url:
        fuente = (
            f'\n<p class="w2k-source">Fuente: '
            f"<a href={quoteattr(chapter.url)}>{escape(chapter.url)}</a></p>"
        )
    linea_meta = f'\n<p class="w2k-meta">{meta}</p>' if meta else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"'
        f' xml:lang="{escape(language)}" lang="{escape(language)}">\n'
        f"<head>\n<title>{titulo}</title>\n"
        '<meta charset="utf-8"/>\n'
        f'<link rel="stylesheet" type="text/css" href="{CSS_NAME}"/>\n'
        "</head>\n<body>\n"
        f"<h1>{titulo}</h1>{linea_meta}\n"
        f"{cuerpo}{fuente}\n"
        "</body>\n</html>\n"
    )


def _cover_xhtml(title: str, *, language: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"'
        f' xml:lang="{escape(language)}" lang="{escape(language)}">\n'
        f"<head>\n<title>{escape(title)}</title>\n"
        '<meta charset="utf-8"/>\n'
        f'<link rel="stylesheet" type="text/css" href="{CSS_NAME}"/>\n'
        "</head>\n<body>\n"
        f'<div class="w2k-cover"><img src="{COVER_IMAGE}" alt={quoteattr(title)}/></div>\n'
        "</body>\n</html>\n"
    )


def _nav_xhtml(title: str, pages: list[tuple[str, str]], *, language: str, cover: bool) -> str:
    entradas = "\n".join(
        f'      <li><a href={quoteattr(nombre)}>{escape(rotulo)}</a></li>'
        for nombre, rotulo in pages
    )
    # `epub:type="landmarks"` es lo que usa el lector para el botón «ir al
    # principio del texto», que en un artículo debe saltarse la portada.
    marcas = ""
    if cover:
        marcas = (
            '\n  <nav epub:type="landmarks" hidden="hidden">\n'
            "    <ol>\n"
            f'      <li><a epub:type="cover" href="{COVER_PAGE}">Portada</a></li>\n'
            f'      <li><a epub:type="bodymatter" href={quoteattr(pages[0][0])}>Texto</a></li>\n'
            "    </ol>\n  </nav>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"'
        f' xml:lang="{escape(language)}" lang="{escape(language)}">\n'
        f"<head>\n<title>{escape(title)}</title>\n"
        '<meta charset="utf-8"/>\n</head>\n<body>\n'
        '  <nav epub:type="toc" id="toc">\n'
        "    <h1>Contenido</h1>\n    <ol>\n"
        f"{entradas}\n"
        f"    </ol>\n  </nav>{marcas}\n</body>\n</html>\n"
    )


def _toc_ncx(title: str, pages: list[tuple[str, str]], *, identifier: str) -> str:
    puntos = "\n".join(
        f'  <navPoint id="np-{i}" playOrder="{i}">\n'
        f"    <navLabel><text>{escape(rotulo)}</text></navLabel>\n"
        f"    <content src={quoteattr(nombre)}/>\n"
        f"  </navPoint>"
        for i, (nombre, rotulo) in enumerate(pages, start=1)
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        "<head>\n"
        f'  <meta name="dtb:uid" content={quoteattr(identifier)}/>\n'
        '  <meta name="dtb:depth" content="1"/>\n'
        '  <meta name="dtb:totalPageCount" content="0"/>\n'
        '  <meta name="dtb:maxPageNumber" content="0"/>\n'
        "</head>\n"
        f"<docTitle><text>{escape(title)}</text></docTitle>\n"
        f"<navMap>\n{puntos}\n</navMap>\n</ncx>\n"
    )


def _opf(
    *,
    title: str,
    author: str,
    language: str,
    identifier: str,
    modified: str,
    pages: list[tuple[str, str]],
    images: list[Image],
    cover: bool,
    source_url: str,
    description: str,
) -> str:
    meta: list[str] = [
        f'    <dc:identifier id="pub-id">{escape(identifier)}</dc:identifier>',
        f"    <dc:title>{escape(title)}</dc:title>",
        f"    <dc:language>{escape(language)}</dc:language>",
        f'    <meta property="dcterms:modified">{modified}</meta>',
    ]
    if author:
        meta.append(f'    <dc:creator id="creator">{escape(author)}</dc:creator>')
        meta.append(
            '    <meta refines="#creator" property="role" scheme="marc:relators">aut</meta>'
        )
    if source_url:
        meta.append(f"    <dc:source>{escape(source_url)}</dc:source>")
    if description:
        meta.append(f"    <dc:description>{escape(description)}</dc:description>")
    meta.append(f"    <dc:date>{modified[:10]}</dc:date>")
    meta.append("    <dc:publisher>web2kindle</dc:publisher>")
    if cover:
        # La forma EPUB 2. Redundante sobre el papel, imprescindible en la
        # práctica: es la que mira el conversor de Amazon.
        meta.append('    <meta name="cover" content="cover-image"/>')

    manifiesto: list[str] = [
        f'    <item id="css" href="{CSS_NAME}" media-type="text/css"/>',
        '    <item id="nav" href="nav.xhtml" properties="nav"'
        ' media-type="application/xhtml+xml"/>',
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
    ]
    espina: list[str] = []
    guia: list[str] = []

    if cover:
        manifiesto.append(
            f'    <item id="cover-image" href="{COVER_IMAGE}" media-type="image/jpeg"'
            ' properties="cover-image"/>'
        )
        manifiesto.append(
            f'    <item id="cover-page" href="{COVER_PAGE}" media-type="application/xhtml+xml"/>'
        )
        espina.append('    <itemref idref="cover-page" linear="no"/>')
        guia.append(f'    <reference type="cover" title="Portada" href="{COVER_PAGE}"/>')

    for numero, (nombre, _rotulo) in enumerate(pages, start=1):
        ident = f"art{numero:03d}"
        manifiesto.append(
            f"    <item id={quoteattr(ident)} href={quoteattr(nombre)}"
            ' media-type="application/xhtml+xml"/>'
        )
        espina.append(f"    <itemref idref={quoteattr(ident)}/>")

    for numero, imagen in enumerate(images, start=1):
        manifiesto.append(
            f'    <item id="img{numero:03d}" href={quoteattr(imagen.name)}'
            f" media-type={quoteattr(imagen.media_type)}/>"
        )

    guia.append(f'    <reference type="text" title="Texto" href={quoteattr(pages[0][0])}/>')

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        + "\n".join(meta)
        + "\n  </metadata>\n  <manifest>\n"
        + "\n".join(manifiesto)
        + '\n  </manifest>\n  <spine toc="ncx">\n'
        + "\n".join(espina)
        + "\n  </spine>\n  <guide>\n"
        + "\n".join(guia)
        + "\n  </guide>\n</package>\n"
    )


# ------------------------------------------------------------------- utilidades
def _xml_safe(fragment: str) -> str:
    """Garantiza que el fragmento es XML bien formado.

    El XHTML de un EPUB es XML de verdad: un `<br>` sin cerrar o un `&` suelto
    y el lector se niega a abrir el libro entero. La limpieza previa ya pasa por
    BeautifulSoup, que cierra las etiquetas vacías y escapa lo que toca, pero
    esto es lo bastante grave como para comprobarlo antes de empaquetar.
    """
    fragment = (fragment or "").strip()
    if not fragment:
        return "<p>(El artículo se quedó sin cuerpo.)</p>"
    if _parses(fragment):
        return fragment

    from bs4 import BeautifulSoup

    reparado = BeautifulSoup(fragment, "html.parser").decode()
    if _parses(reparado):
        return reparado

    # Último recurso: se salva el texto y se pierde el marcado. Preferible a
    # entregar un EPUB que no abre.
    texto = BeautifulSoup(fragment, "html.parser").get_text("\n", strip=True)
    return "\n".join(f"<p>{escape(linea)}</p>" for linea in texto.splitlines() if linea.strip())


def _parses(fragment: str) -> bool:
    try:
        ET.fromstring(f"<root>{fragment}</root>")
    except ET.ParseError:
        return False
    return True


def slugify(text: str, *, max_length: int = 70) -> str:
    """Nombre de fichero ASCII para el adjunto del correo."""
    limpio = unicodedata.normalize("NFKD", text or "")
    limpio = limpio.encode("ascii", "ignore").decode("ascii").lower()
    limpio = re.sub(r"[^a-z0-9]+", "-", limpio).strip("-")
    return limpio[:max_length].strip("-") or "articulo"
