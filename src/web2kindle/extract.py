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
import re
import unicodedata
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlsplit

import trafilatura

from . import browser, clean
from .config import Config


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
        with urllib.request.urlopen(request, timeout=cfg.timeout) as response:
            raw = response.read()
            encoding = (response.headers.get("Content-Encoding") or "").lower()
            content_type = (response.headers.get("Content-Type") or "").lower()
            final_url = response.geturl() or url
    except urllib.error.HTTPError as exc:
        raise ExtractError(f"El servidor respondió {exc.code} ({exc.reason}) para {url}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ExtractError(f"No se pudo descargar {url}: {exc}") from exc

    if encoding == "gzip":
        raw = gzip.decompress(raw)
    elif encoding == "deflate":
        # Algunos servidores mandan deflate crudo, sin la cabecera zlib.
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            raw = zlib.decompress(raw, -zlib.MAX_WBITS)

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
    page, final_url = fetch(url, cfg)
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
