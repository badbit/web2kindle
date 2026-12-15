"""Deja el artículo en el HTML mínimo que un Kindle sabe maquetar bien.

La diferencia con la versión anterior de web2kindle está aquí: en vez de ir
tachando lo que molesta —una lista negra que siempre se queda corta— se
conserva **solo** lo que está en la lista blanca. Todo lo demás se desenvuelve
conservando el texto. El resultado es que da igual lo raro que sea el marcado
de origen: al EPUB llega siempre el mismo puñado de etiquetas, sin `class`, sin
`style` y sin `div` anidados quince veces.

Que no haya `class` ni `style` es lo que permite que la hoja de estilo sea
cuatro reglas y que el lector del Kindle mande sobre la tipografía.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

# Lo único que sobrevive. Sin `div` ni `span`: no aportan nada a la lectura y
# son el vehículo habitual del ruido.
KEEP_TAGS = frozenset(
    {
        "p", "br", "hr",
        "h1", "h2", "h3", "h4", "h5", "h6",
        "ul", "ol", "li", "dl", "dt", "dd",
        "blockquote", "pre", "code",
        "em", "strong", "i", "b", "sub", "sup", "small",
        "a", "img", "figure", "figcaption",
        "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption",
    }
)

# Etiquetas que se borran enteras, con su contenido: no es texto del artículo.
DROP_TAGS = frozenset(
    {
        "script", "style", "noscript", "iframe", "object", "embed", "applet",
        "form", "input", "select", "textarea", "button", "svg", "canvas",
        "video", "audio", "source", "track", "map", "area", "template",
        "nav", "aside", "footer", "header",
    }
)

# Atributos permitidos, por etiqueta. Lo que no aparezca aquí se va.
KEEP_ATTRS = {
    "a": {"href"},
    "img": {"src", "alt"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
}

# Etiquetas donde un texto suelto no pinta nada: solo admiten hijos concretos.
_SIN_TEXTO_SUELTO = ("ul", "ol", "table", "tbody", "thead", "tr", "figure")

LAZY_SRC_ATTRS = ("data-src", "data-original", "data-lazy-src", "data-hi-res-src", "data-url")
SRCSET_ATTRS = ("srcset", "data-srcset", "data-lazy-srcset", "imagesrcset")

TRACKING_MARKERS = (
    "doubleclick.net", "google-analytics.com", "googletagmanager.com",
    "scorecardresearch", "pixel.wp.com", "stats.wordpress.com", "feedburner.com/~ff",
    "/pixel.gif", "/pixel.png", "/track.gif", "/tracker", "/beacon", "/telemetry",
    "1x1.gif", "spacer.gif", "blank.gif",
)

# Enlaces que no llevan al lector a ninguna parte: son botones de la interfaz
# del sitio. El «[editar]» de cada sección en MediaWiki es el caso típico, y
# sale en todos los artículos de Wikipedia.
UI_LINK_RE = re.compile(r"[?&](ve)?action=(edit|editsource)\b|[?&]action=history\b", re.IGNORECASE)

# …pero el mismo `action=edit` aparece en los enlaces rojos de Wikipedia, que
# sí son texto del artículo. Solo se borra el enlace si además lo que se lee es
# el rótulo del botón.
UI_LINK_TEXT_RE = re.compile(
    r"^\s*\[?\s*(edit|editar|edit\s+source|editar\s+(el\s+)?(código|codigo)(\s+fuente)?|"
    r"history|historial|view\s+history|ver\s+historial)\s*\]?\s*$",
    re.IGNORECASE,
)

# Restos habituales de la maquetación de origen que trafilatura deja pasar.
BOILERPLATE_RE = re.compile(
    r"^\s*(compartir|share|comparte|publicidad|advertisement|anuncio|"
    r"lee también|leer más|read more|continue reading|seguir leyendo|"
    r"suscríbete|subscribe|newsletter|síguenos|follow us|"
    r"copyright|todos los derechos reservados|all rights reserved)\b",
    re.IGNORECASE,
)


def clean(html: str, *, base_url: str = "") -> str:
    """Devuelve el fragmento del artículo reducido a la lista blanca."""
    if not html or not html.strip():
        return ""

    soup = BeautifulSoup(html, "html.parser")

    for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()
    for tag in soup.find_all(list(DROP_TAGS)):
        tag.decompose()

    # Las imágenes van antes que la poda general, porque su URL real puede
    # estar escondida en un `data-*` que la poda se llevaría por delante.
    for img in soup.find_all("img"):
        _clean_img(img, base_url)
    for anchor in soup.find_all("a"):
        _clean_anchor(anchor, base_url)

    _prune(soup)
    _drop_ui_links(soup)
    _drop_boilerplate(soup)
    _collapse_empty(soup)

    body = soup.body
    return (body.decode_contents() if body else soup.decode()).strip()


# ------------------------------------------------------------------- podado
def _prune(soup: BeautifulSoup) -> None:
    """Desenvuelve lo que no está en la lista blanca y limpia los atributos."""
    for tag in soup.find_all(True):
        if tag.name in ("html", "body"):
            continue
        if tag.name not in KEEP_TAGS:
            tag.unwrap()                          # se queda el texto, se va la etiqueta
            continue
        permitidos = KEEP_ATTRS.get(tag.name, frozenset())
        for attr in list(tag.attrs):
            if attr not in permitidos:
                del tag[attr]


def _best_srcset(img: Tag) -> str:
    """El candidato `srcset` más grande (hasta 1600w); cadena vacía si no hay.

    El parseo es simple (sin comas dentro de las URL, que solo aparecen en
    `data:`) y sirve para el caso habitual: `src` pequeño de reserva y la
    foto buena declarada en `srcset`.
    """
    mejor, mejor_ancho = "", -1
    for attr in SRCSET_ATTRS:
        for entrada in (img.get(attr) or "").split(","):
            partes = entrada.split()
            if not partes or partes[0].startswith("data:"):
                continue
            ancho = 0
            if len(partes) > 1 and partes[1].endswith("w") and partes[1][:-1].isdigit():
                ancho = int(partes[1][:-1])
            if ancho > mejor_ancho:
                mejor, mejor_ancho = partes[0], ancho
    if mejor_ancho > 1600:
        return mejor                      # el mayor disponible; ya lo reduce Pillow
    return mejor


def _clean_img(img: Tag, base_url: str) -> None:
    src = (img.get("src") or "").strip()
    # Muchos sitios dejan en `src` un GIF transparente o un SVG de relleno y
    # guardan la imagen buena en un `data-*`.
    if not src or src.startswith("data:image/svg") or src.startswith("data:image/gif"):
        for attr in LAZY_SRC_ATTRS:
            if candidate := (img.get(attr) or "").strip():
                src = candidate
                break
    if not src or src.startswith("data:image/svg") or src.startswith("data:image/gif"):
        if candidate := _best_srcset(img):
            src = candidate
    elif (srcset_best := _best_srcset(img)) and any(
        a in img.attrs for a in SRCSET_ATTRS
    ):
        # `src` presente pero declarado solo; si hay srcset con anchos, manda
        # el mayor candidato (el `src` suele ser la versión pequeña).
        src = srcset_best
    if not src or _is_tracker(img, src):
        _remove_with_container(img)
        return
    img.attrs = {"src": _absolutize(src, base_url), "alt": (img.get("alt") or "").strip()}


def _is_tracker(img: Tag, src: str) -> bool:
    low = src.lower()
    if any(marker in low for marker in TRACKING_MARKERS):
        return True
    for attr in ("width", "height"):
        value = str(img.get(attr) or "").strip().rstrip("px")
        if value.isdigit() and int(value) <= 2:
            return True
    return False


def _clean_anchor(anchor: Tag, base_url: str) -> None:
    href = (anchor.get("href") or "").strip()
    # Un enlace a un ancla que no existe dentro del EPUB es un enlace roto en el
    # lector; y `javascript:` no significa nada fuera del navegador.
    if (
        not href
        or href.startswith("#")
        or href.lower().startswith(("javascript:", "vbscript:", "file:"))
    ):
        anchor.unwrap()                  # un file:// de origen no vale en el EPUB
        return
    absoluto = _absolutize(href, base_url)
    if absoluto.lower().startswith("file:"):   # relativo resuelto contra un fichero
        anchor.unwrap()
        return
    # Las llamadas de nota al pie («[1]») apuntan al ancla del artículo original:
    # como texto siguen valiendo, como enlace no llevan a ninguna parte.
    if re.fullmatch(r"\[\s*\d+\s*\]|\d+", anchor.get_text(strip=True) or "") and "#" in absoluto:
        anchor.unwrap()
        return
    anchor.attrs = {"href": absoluto}


def _absolutize(url: str, base_url: str) -> str:
    if not base_url or url.startswith(("data:", "mailto:", "tel:")) or urlparse(url).scheme:
        return url
    return urljoin(base_url, url)


def _remove_with_container(img: Tag) -> None:
    """Borra la imagen y, de paso, el `figure` que se quede sin nada dentro."""
    parent = img.parent
    img.decompose()
    while parent is not None and parent.name in ("figure", "picture", "p", "div", "span"):
        if parent.find("img") or parent.get_text(strip=True):
            return
        grandparent = parent.parent
        parent.decompose()
        parent = grandparent


def _drop_ui_links(soup: BeautifulSoup) -> None:
    """Borra los enlaces de interfaz y el corchete que suele acompañarlos.

    Wikipedia deja `<h2>Historia</h2>[<p><a …>editar</a>]</p>`: quitar solo el
    enlace deja los corchetes sueltos, que en el Kindle se leen fatal. Por eso
    se elimina el bloque entero y se repasan los hermanos de texto.
    """
    for anchor in soup.find_all("a", href=True):
        if not UI_LINK_RE.search(anchor["href"]):
            continue
        if not UI_LINK_TEXT_RE.match(anchor.get_text(" ", strip=True)):
            anchor.unwrap()                       # enlace rojo: el texto se queda
            continue
        bloque = anchor
        # Subir mientras el contenedor no tenga más texto que el propio enlace:
        # así se lleva el `<p>` que solo envuelve al botón, pero nunca un
        # párrafo de verdad que además incluya un enlace de edición.
        while (
            bloque.parent is not None
            and bloque.parent.name in ("p", "li", "small", "em", "strong")
            and bloque.parent.get_text(strip=True).strip("[]() ") == anchor.get_text(strip=True)
        ):
            bloque = bloque.parent
        _strip_orphan_brackets(bloque)
        bloque.decompose()


def _strip_orphan_brackets(tag: Tag) -> None:
    """Quita el `[` de antes y el `]` de después de lo que se va a borrar."""
    previo = tag.previous_sibling
    if isinstance(previo, NavigableString) and previo.rstrip().endswith("["):
        previo.replace_with(previo.rstrip()[:-1])
    siguiente = tag.next_sibling
    if isinstance(siguiente, NavigableString) and siguiente.lstrip().startswith("]"):
        siguiente.replace_with(siguiente.lstrip()[1:])


def _drop_boilerplate(soup: BeautifulSoup) -> None:
    """Quita los párrafos sueltos que son restos de la interfaz del sitio."""
    for tag in soup.find_all(["p", "li"]):
        if tag.find("img"):
            continue
        texto = tag.get_text(" ", strip=True)
        # Solo si es corto: un párrafo largo que empiece por «Lee también» es
        # texto del artículo, no un rótulo de navegación.
        if texto and len(texto) < 60 and BOILERPLATE_RE.match(texto):
            tag.decompose()


def _collapse_empty(soup: BeautifulSoup) -> None:
    """Elimina los contenedores que se han quedado vacíos tras la poda.

    Se repite hasta que no cambia nada: al vaciar un `li` puede quedarse vacía
    la `ul` que lo contenía, y así hacia arriba.
    """
    for _ in range(6):
        borrados = 0
        for tag in soup.find_all(["p", "li", "ul", "ol", "figure", "blockquote", "td", "tr"]):
            if tag.find(["img", "br", "hr", "table"]):
                continue
            if not tag.get_text(strip=True):
                tag.decompose()
                borrados += 1
        if not borrados:
            break

    # Espacios en blanco sueltos entre bloques: no aportan y engordan el XHTML.
    for node in list(soup.find_all(string=True)):
        hueco = isinstance(node, NavigableString) and not node.strip()
        if hueco and node.parent is not None and node.parent.name in _SIN_TEXTO_SUELTO:
            node.extract()


def drop_leading_heading(html: str, title: str) -> str:
    """Quita el titular repetido al principio del cuerpo.

    El capítulo ya imprime su propio `<h1>` con el título del artículo, y casi
    todas las páginas traen ese mismo titular como primer elemento del texto
    extraído. Sin esto, el Kindle enseña el título dos veces seguidas.
    """
    if not html or not title:
        return html

    soup = BeautifulSoup(html, "html.parser")
    raiz = soup.body or soup
    # Solo los dos primeros elementos: más abajo, un encabezado igual al título
    # ya es una sección del artículo y hay que respetarla.
    for elemento in [t for t in raiz.find_all(True, recursive=False)][:2]:
        if elemento.name not in ("h1", "h2", "h3"):
            continue
        if _same_title(elemento.get_text(" ", strip=True), title):
            elemento.decompose()
            break
    return (soup.body.decode_contents() if soup.body else soup.decode()).strip()


def _same_title(heading: str, title: str) -> bool:
    """Compara dos titulares sin fijarse en tildes, mayúsculas ni puntuación."""
    a, b = _norm_title(heading), _norm_title(title)
    if not a or not b:
        return False
    # Uno de los dos suele venir recortado (el `<title>` con el nombre del medio
    # quitado, o el titular de la página sin el subtítulo).
    largo, corto = (a, b) if len(a) >= len(b) else (b, a)
    return largo.startswith(corto) and len(corto) >= len(largo) * 0.6


def _norm_title(value: str) -> str:
    plano = unicodedata.normalize("NFKD", value.casefold())
    return "".join(c for c in plano if c.isalnum() and not unicodedata.combining(c))


def text_of(html: str) -> str:
    """Texto plano del fragmento, para contar caracteres y decidir si sirve."""
    if not html:
        return ""
    return BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
