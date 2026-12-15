"""De una URL al artículo: descarga, extracción y metadatos.

Se intenta por orden y se para en cuanto hay bastante texto:

1. **Estático.** Se baja el HTML y se le pasa a trafilatura. Cubre casi todo y
   tarda un segundo.
2. **JSON-LD.** Muchos medios publican el artículo entero en un
   `<script type="application/ld+json">` aunque el cuerpo visible venga
   recortado. Sale gratis y a veces rescata la página sin abrir el navegador.
3. **Renderizado.** Chrome sin cabeza por CDP (`browser.render`), que además
   atraviesa el shadow DOM. Es lo que salva a los sitios hechos con componentes
   web, donde el HTML servido es un cascarón.

Se conserva **el intento que más texto dé**, no el último: renderizar no siempre
mejora las cosas, y en algunos sitios trafilatura se orienta mejor con el HTML
crudo que con el DOM ya montado.

Nota sobre trafilatura: no se le pasa `favor_precision=True`. Suena bien, pero
en la práctica se lleva por delante los encabezados —en un artículo de prueba
pasó de 7 `<h2>` a ninguno— y para leer un texto largo en el Kindle esa
estructura es justo lo que hace falta.
"""

from __future__ import annotations

import gzip
import json
import mimetypes
import re
import unicodedata
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import trafilatura

from . import browser, clean, net
from .config import Config

# Una página no necesita más para ser un artículo; sin tope, un servidor
# hostil o roto puede agotar la memoria (y gzip descomprimir sin límite).
MAX_PAGE_BYTES = 20 * 1024 * 1024
_CHUNK = 64 * 1024


class ExtractError(RuntimeError):
    """No se pudo obtener un artículo de la URL."""


@dataclass(slots=True)
class Article:
    """Lo que hace falta para montar el libro."""

    url: str
    title: str = ""
    author: str = ""
    site: str = ""
    date: str = ""                     # ISO, tal y como lo dé la página
    language: str = ""
    html: str = ""                     # fragmento ya limpio
    images: list = field(default_factory=list)
    method: str = ""                   # de dónde salió: estático, json-ld, navegador

    @property
    def chars(self) -> int:
        return len(clean.text_of(self.html))

    @property
    def domain(self) -> str:
        return domain_of(self.url)

    def display_author(self) -> str:
        """Autor para la portada y los metadatos, con el sitio como respaldo."""
        return self.author or self.site or self.domain

    def display_date(self) -> str:
        """Fecha de publicación en castellano, o nada si la página no la da.

        Poner la fecha de hoy cuando no se sabe es peor que no poner ninguna:
        en la portada se lee como la fecha del artículo y miente.
        """
        try:
            value = date.fromisoformat((self.date or "")[:10])
        except ValueError:
            return ""
        return f"{value.day} de {_MESES[value.month - 1]} de {value.year}"


_MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)

_TRAFILATURA_OPTS = {
    "output_format": "html",
    "include_comments": False,
    "include_tables": True,
    "include_images": True,
    "include_links": True,
    "include_formatting": True,
}


# ------------------------------------------------------------------ descarga
def fetch(url: str, cfg: Config) -> tuple[str, str]:
    """Baja la página. Devuelve `(html, url_final)` tras las redirecciones."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": cfg.user_agent,
            # Sin `br`: descomprimirlo necesitaría el módulo brotli y no merece
            # una dependencia más; los servidores caen a gzip sin protestar.
            "Accept-Encoding": "gzip, deflate",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "es,en;q=0.8",
        },
    )
    try:
        with net.open_url(
            request, timeout=cfg.timeout, allow_private=cfg.allow_private_urls
        ) as response:
            chunks: list[bytes] = []
            total = 0
            while chunk := response.read(_CHUNK):
                total += len(chunk)
                if total > MAX_PAGE_BYTES:
                    raise ExtractError(
                        f"{url} supera {MAX_PAGE_BYTES // 1024 // 1024} MB: no parece un artículo"
                    )
                chunks.append(chunk)
            raw = b"".join(chunks)
            encoding = (response.headers.get("Content-Encoding") or "").lower()
            content_type = (response.headers.get("Content-Type") or "").lower()
            final_url = response.geturl() or url
    except ExtractError:
        raise
    except net.UnsafeURLError as exc:
        raise ExtractError(f"URL no permitida: {exc}") from exc
    except urllib.error.HTTPError as exc:
        raise ExtractError(f"El servidor respondió {exc.code} ({exc.reason}) para {url}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ExtractError(f"No se pudo descargar {url}: {exc}") from exc

    try:
        if encoding == "gzip":
            raw = gzip.decompress(raw)
        elif encoding == "deflate":
            # Algunos servidores mandan deflate crudo, sin la cabecera zlib.
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
    except (OSError, zlib.error) as exc:
        raise ExtractError(f"Respuesta comprimida ilegible de {url}: {exc}") from exc
    if len(raw) > MAX_PAGE_BYTES * 4:            # bomba de descompresión
        raise ExtractError(f"{url} se descomprime a algo inverosímil; se aborta")

    if "html" not in content_type and "xml" not in content_type:
        if content_type.startswith("application/pdf"):
            raise ExtractError(
                f"{url} sirve un PDF, no una página. Mándalo al Kindle por correo tal cual."
            )
        if content_type and not content_type.startswith("text/"):
            raise ExtractError(f"{url} no es una página web (Content-Type: {content_type})")

    return _decode(raw, content_type), final_url


def _decode(raw: bytes, content_type: str) -> str:
    """Pasa los bytes a texto usando la codificación que declare la página."""
    if match := re.search(r"charset=([\w-]+)", content_type):
        try:
            return raw.decode(match.group(1), "replace")
        except LookupError:
            pass
    head = raw[:4096].decode("ascii", "ignore")
    for pattern in (r'<meta[^>]+charset=["\']?([\w-]+)', r'encoding=["\']([\w-]+)["\']'):
        if match := re.search(pattern, head, re.IGNORECASE):
            try:
                return raw.decode(match.group(1), "replace")
            except LookupError:
                continue
    return raw.decode("utf-8", "replace")


# -------------------------------------------------------------- ficheros locales
_FILE_SUFFIXES = {".md", ".markdown", ".html", ".htm", ".txt"}


def article_from_file(path: str | Path, cfg: Config) -> Article:
    """Lee un `.md`/`.html`/`.txt` del disco y lo deja como un artículo más.

    El markdown ya es texto del autor: se convierte a HTML y se limpia, sin
    pasar por trafilatura. El HTML guardado sí pasa por la extracción normal,
    con un respaldo a la limpieza directa si trafilatura no encuentra
    artículo (un fragmento suelto, sin estructura de página). Las imágenes
    relativas se resuelven contra la carpeta del fichero (`file://`), que
    `images` sabe leer. No se exige `ABORT_CHARS`: un fichero corto pero
    legítimo es del usuario, no basura de extracción; solo se aborta con cero.
    """
    ruta = Path(path).expanduser()
    if not ruta.is_file():
        raise ExtractError(f"No existe el fichero: {ruta}")
    sufijo = ruta.suffix.lower()
    if sufijo not in _FILE_SUFFIXES:
        raise ExtractError(
            f"{ruta.name}: formato no soportado ({sufijo or 'sin extensión'}). "
            "Uso .md, .markdown, .html, .htm o .txt"
        )
    if ruta.stat().st_size > MAX_PAGE_BYTES:
        raise ExtractError(f"{ruta} supera {MAX_PAGE_BYTES // 1024 // 1024} MB")
    raw = ruta.read_bytes()
    uri = ruta.resolve().as_uri()

    if sufijo in (".md", ".markdown"):
        meta, texto = _front_matter(raw.decode("utf-8", "replace"))
        fragmento = _markdown_a_html(texto)
        article = Article(
            url=uri,
            title=meta.get("title") or _first_heading(fragmento) or _title_from_name(ruta),
            author=meta.get("author", ""),
            date=meta.get("date", ""),
            language=meta.get("language") or meta.get("lang") or cfg.language,
            html=clean.clean(fragmento, base_url=uri),
            method="fichero",
        )
    elif sufijo == ".txt":
        texto = _decode(raw, "text/plain; charset=utf-8")
        fragmento = "".join(
            f"<p>{_escape(p.strip())}</p>"
            for p in re.split(r"\n\s*\n", texto) if p.strip()
        )
        article = Article(
            url=uri, title=_title_from_name(ruta), language=cfg.language,
            html=clean.clean(fragmento, base_url=uri), method="fichero",
        )
    else:                                    # .html / .htm
        tipo = mimetypes.guess_type(ruta.name)[0] or "text/html"
        texto = _decode(raw, tipo)
        article = _from_html(texto, uri, cfg, method="fichero")
        if article.chars == 0:               # fragmento sin estructura de artículo
            article.html = clean.clean(texto, base_url=uri)
            _fill_metadata(article, texto, uri, cfg)
            if not article.title or article.title == article.domain:
                article.title = _first_heading(article.html) or _title_from_name(ruta)

    if not article.chars:
        raise ExtractError(f"{ruta} no contiene texto aprovechable")
    if not article.title:
        article.title = _title_from_name(ruta)
    return article


def read_epub_metadata(path: str | Path) -> dict[str, str]:
    """Metadatos básicos (`title`/`author`/`language`) de un EPUB, sin tocarlo.

    Un EPUB de entrada no se reconstruye (perdería portada, índice, fuentes
    y notas); se reenvía tal cual. Esto solo lee `content.opf`, vía
    `META-INF/container.xml`, para titular el correo y el fichero.
    """
    import xml.etree.ElementTree as ET
    import zipfile

    ruta = Path(path).expanduser()
    if not ruta.is_file():
        raise ExtractError(f"No existe el fichero: {ruta}")
    try:
        with zipfile.ZipFile(ruta) as zf:
            nombres = set(zf.namelist())
            if "mimetype" not in nombres or "META-INF/container.xml" not in nombres:
                raise ExtractError(f"{ruta.name} no parece un EPUB válido")
            if zf.read("mimetype").strip() != b"application/epub+zip":
                raise ExtractError(f"{ruta.name} no parece un EPUB válido")
            container = ET.fromstring(zf.read("META-INF/container.xml"))
            opf_path = ""
            for elemento in container.iter():
                if elemento.tag.rsplit("}", 1)[-1] == "rootfile":
                    opf_path = elemento.attrib.get("full-path", "")
                    break
            if not opf_path or opf_path not in nombres:
                raise ExtractError(f"{ruta.name} no parece un EPUB válido")
            raiz = ET.fromstring(zf.read(opf_path))
    except ExtractError:
        raise
    except Exception as exc:             # BadZipFile, XML roto, cifrado…
        raise ExtractError(f"No se pudo leer {ruta.name} como EPUB: {exc}") from exc

    meta: dict[str, str] = {}
    for elemento in raiz.iter():
        nombre = elemento.tag.rsplit("}", 1)[-1]
        texto = (elemento.text or "").strip()
        if not texto:
            continue
        if nombre == "title" and "title" not in meta:
            meta["title"] = texto
        elif nombre == "creator" and "author" not in meta:
            meta["author"] = texto
        elif nombre == "language" and "language" not in meta:
            meta["language"] = texto
    return meta


def _title_from_name(ruta: Path) -> str:
    return re.sub(r"[-_]+", " ", ruta.stem).strip() or "Sin título"


def _first_heading(fragmento: str) -> str:
    match = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", fragmento, re.DOTALL | re.IGNORECASE)
    if not match:
        return ""
    from bs4 import BeautifulSoup

    return BeautifulSoup(match.group(1), "html.parser").get_text(" ", strip=True)


def _front_matter(texto: str) -> tuple[dict[str, str], str]:
    """Extrae `title/author/date/language` de un bloque inicial `---…---`."""
    if not texto.startswith("---"):
        return {}, texto
    fin = texto.find("\n---", 3)
    if fin < 0:
        return {}, texto
    meta: dict[str, str] = {}
    for linea in texto[3:fin].splitlines():
        clave, sep, valor = linea.partition(":")
        if sep:
            meta[clave.strip().lower()] = valor.strip().strip("\"'")
    resto = texto[fin + 4:]
    return meta, resto.lstrip("\n")


def _markdown_a_html(texto: str) -> str:
    import markdown as md_lib

    return md_lib.markdown(
        texto, extensions=["extra"], output_format="html5"
    )


# ---------------------------------------------------------------- extracción
def extract_article(
    url: str,
    cfg: Config,
    *,
    force_js: bool = False,
    allow_js: bool = True,
    on_progress=None,
) -> Article:
    """Devuelve el artículo de `url`, probando las estrategias por orden."""
    say = on_progress or (lambda _message: None)

    if force_js:
        say("Renderizando con el navegador")
        html = browser.render(
            url, chrome_bin=cfg.chrome_bin, budget=cfg.browser_budget, user_agent=cfg.user_agent
        )
        article = _from_html(html, url, cfg, method="navegador")
        _assert_usable(article, cfg, url)
        return article

    say("Descargando la página")
    try:
        page, final_url = fetch(url, cfg)
    except ExtractError as exc:
        # Un 403/bloqueo es justo el caso en que el navegador puede funcionar:
        # no abortar antes de intentarlo.
        if not allow_js:
            raise
        say(f"La descarga estática falló ({exc}); se intenta con el navegador")
        try:
            html = browser.render(
                url, chrome_bin=cfg.chrome_bin, budget=cfg.browser_budget,
                user_agent=cfg.user_agent,
            )
        except browser.BrowserError:
            raise exc from None
        article = _from_html(html, url, cfg, method="navegador")
        _assert_usable(article, cfg, url)
        return article
    best = _from_html(page, final_url, cfg, method="estático")
    say(f"Extracción estática: {best.chars} caracteres")

    if best.chars < cfg.min_chars and (candidate := _from_json_ld(page, final_url, cfg)):
        say(f"JSON-LD del propio sitio: {candidate.chars} caracteres")
        if candidate.chars > best.chars:
            best = candidate

    if best.chars < cfg.min_chars and allow_js:
        say("Poco texto: la página parece necesitar JavaScript, renderizando")
        try:
            rendered_html = browser.render(
                url,
                chrome_bin=cfg.chrome_bin,
                budget=cfg.browser_budget,
                user_agent=cfg.user_agent,
            )
        except browser.BrowserError as exc:
            say(f"El renderizado no salió adelante: {exc}")
        else:
            rendered = _from_html(rendered_html, final_url, cfg, method="navegador")
            say(f"Con navegador: {rendered.chars} caracteres")
            if rendered.chars > best.chars:
                best = rendered
            else:
                say("El renderizado no mejoró; se conserva la versión estática")

    _assert_usable(best, cfg, url)
    return best


def _assert_usable(article: Article, cfg: Config, url: str) -> None:
    """Suelo duro: sin texto no se manda nada al Kindle.

    Hace falta porque una URL mal escrita, un 404 con plantilla o un muro de
    pago completo producen un documento perfectamente válido y vacío.
    """
    if article.chars >= cfg.abort_chars:
        return
    raise ExtractError(
        f"Solo se extrajeron {article.chars} caracteres de {url}: no hay artículo que enviar.\n"
        "   Comprueba la URL, o fuerza el renderizado con --js si la página monta el "
        "texto con JavaScript."
    )


def _from_html(page: str, url: str, cfg: Config, *, method: str) -> Article:
    extracted = trafilatura.extract(page, url=url, **_TRAFILATURA_OPTS) or ""
    article = Article(url=url, html=clean.clean(extracted, base_url=url), method=method)
    _fill_metadata(article, page, url, cfg)
    return article


def _from_json_ld(page: str, url: str, cfg: Config) -> Article | None:
    """Busca el cuerpo del artículo en los datos estructurados de la página."""
    body = ""
    for blob in re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        page,
        re.DOTALL | re.IGNORECASE,
    ):
        try:
            data = json.loads(blob.strip())
        except json.JSONDecodeError:
            continue
        for node in _walk_json(data):
            if (
                isinstance(node, dict)
                and isinstance(node.get("articleBody"), str)
                and len(node["articleBody"]) > len(body)
            ):
                body = node["articleBody"]
    if not body.strip():
        return None

    # `articleBody` suele venir en texto plano, con los párrafos separados por
    # saltos de línea; si ya trae marcado, la limpieza lo respeta.
    if "<p" not in body and "<div" not in body:
        parrafos = [p.strip() for p in re.split(r"\n\s*\n|\r\n\r\n", body) if p.strip()]
        body = "".join(f"<p>{_escape(p)}</p>" for p in parrafos)

    article = Article(url=url, html=clean.clean(body, base_url=url), method="json-ld")
    _fill_metadata(article, page, url, cfg)
    return article


def _walk_json(node):
    """Recorre un JSON-LD, que puede venir suelto, en lista o con `@graph`."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            if isinstance(value, (dict, list)):
                yield from _walk_json(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_json(item)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ----------------------------------------------------------------- metadatos
def _fill_metadata(article: Article, page: str, url: str, cfg: Config) -> None:
    try:
        meta = trafilatura.extract_metadata(page, default_url=url)
    except Exception:                             # trafilatura tropieza con HTML muy roto
        meta = None

    if meta is not None:
        article.title = (meta.title or "").strip()
        article.author = _first_author(meta.author)
        article.site = (meta.sitename or "").strip()
        article.date = (meta.date or "").strip()

    # htmldate, que es quien pone la fecha en trafilatura, no entiende las
    # marcas de tiempo Unix y ante la duda devuelve la de hoy. MSN, por
    # ejemplo, publica `article:published_time` en segundos desde 1970.
    sin_fecha_fiable = not article.date or article.date == date.today().isoformat()
    if sin_fecha_fiable and (declarada := _declared_date(page)):
        article.date = declarada

    if not article.title and (
        match := re.search(r"<title[^>]*>(.*?)</title>", page, re.DOTALL | re.IGNORECASE)
    ):
        article.title = re.sub(r"\s+", " ", _unescape(match.group(1))).strip()
    article.title = (
        _strip_site_suffix(article.title, article.site, article.domain) or article.domain
    )

    article.language = cfg.language or _detect_language(page)


_DATE_META_RE = re.compile(
    r"""<meta[^>]+(?:property|name|itemprop)=["']"""
    r"""(?:article:published_time|og:published_time|datePublished|publish[-_]?date|"""
    r"""date|dc\.date(?:\.issued)?|sailthru\.date)["'][^>]*?content=["']([^"']+)["']""",
    re.IGNORECASE | re.VERBOSE,
)
_DATE_JSON_RE = re.compile(r'"datePublished"\s*:\s*"([^"]+)"')


def _declared_date(page: str) -> str:
    """La fecha que la página declara, en ISO. Cadena vacía si no hay ninguna."""
    for match in (*_DATE_META_RE.finditer(page), *_DATE_JSON_RE.finditer(page)):
        if iso := _parse_date(match.group(1).strip()):
            return iso
    return ""


def _parse_date(value: str) -> str:
    """Acepta ISO 8601 y marcas de tiempo Unix (en segundos o milisegundos)."""
    if not value:
        return ""
    if value.isdigit():
        segundos = int(value)
        if segundos > 10**12:                     # milisegundos
            segundos //= 1000
        # Fuera de este rango no es la fecha de un artículo, es otra cosa.
        if not 315_532_800 < segundos < 4_102_444_800:
            return ""
        return date.fromtimestamp(segundos).isoformat()
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return ""


def _first_author(value: str | None) -> str:
    """trafilatura devuelve los autores separados por `;`. Con uno basta."""
    if not value:
        return ""
    first = value.split(";")[0].strip()
    # Colas de cortesía que ensucian la portada.
    first = re.sub(r"^(por|by|de)\s+", "", first, flags=re.IGNORECASE).strip()
    return first[:120]


# «Título del artículo - El Periódico» y sus variantes.
_SUFFIX_RE = re.compile(r"\s*[|–—\-·•:]\s*[^|–—\-·•:]{2,40}$")

# Etiquetas de dominio que no identifican a nadie y por tanto no sirven para
# reconocer al medio: media internet está en `.com` y empieza por `www`.
_DOMAIN_NOISE = frozenset(
    {"www", "www2", "m", "amp", "com", "org", "net", "edu", "gov", "int", "info", "io", "co"}
)


def _norm(value: str) -> str:
    """Deja solo letras y cifras, sin tildes: «El País» y `elpais` son lo mismo."""
    plano = unicodedata.normalize("NFKD", value.casefold())
    return "".join(c for c in plano if c.isalnum() and not unicodedata.combining(c))


def _site_names(site: str, domain: str) -> set[str]:
    """Formas plausibles del nombre del medio, para buscarlo en el título."""
    nombres = {site} if site else set()
    etiquetas = [p for p in domain.casefold().split(".") if p and p not in _DOMAIN_NOISE]
    nombres.update(etiquetas)
    nombres.add(domain)
    return {n for n in map(_norm, nombres) if n}


def _looks_like_site(suffix: str, names: set[str]) -> bool:
    """¿La cola del título es el nombre del sitio, aunque no coincida entera?

    El `<title>` y la ficha del sitio rara vez dicen lo mismo: uno trae
    «Wikipedia» y el otro «Wikipedia, la enciclopedia libre». Basta con que uno
    empiece por el otro, y solo desde cuatro caracteres: con menos, un dominio
    como `es.` casaría con cualquier cola que empezara por «Es».
    """
    suffix = _norm(suffix)
    if not suffix:
        return False
    return any(
        suffix == nombre
        or (len(nombre) >= 4 and suffix.startswith(nombre))
        or (len(suffix) >= 4 and nombre.startswith(suffix))
        for nombre in names
    )


def _strip_site_suffix(title: str, site: str, domain: str) -> str:
    """Quita el nombre del medio pegado al final del `<title>`.

    Solo si de verdad es el nombre del sitio: recortar por el último guion sin
    mirar se cargaría titulares legítimos («Bell Labs - una historia»).
    """
    title = (title or "").strip()
    if not title:
        return ""
    nombres = _site_names(site, domain)
    match = _SUFFIX_RE.search(title)
    if match and _looks_like_site(match.group(0).strip(" |–—-·•:"), nombres):
        recortado = title[: match.start()].strip()
        if len(recortado) >= 12:                  # no dejar el título en nada
            return recortado
    return title


def _detect_language(page: str) -> str:
    """El `lang` del documento. El Kindle lo usa para partir palabras."""
    if match := re.search(r"<html[^>]*\blang=[\"']([A-Za-z]{2}(?:-[A-Za-z0-9]{2,8})?)", page):
        return match.group(1)
    if match := re.search(
        r'<meta[^>]+http-equiv=["\']content-language["\'][^>]+content=["\']([\w-]+)',
        page,
        re.IGNORECASE,
    ):
        return match.group(1)
    return ""


def _unescape(text: str) -> str:
    import html as _html

    return _html.unescape(text)


def domain_of(url: str) -> str:
    host = urlsplit(url).hostname or ""
    return host[4:] if host.startswith("www.") else host
