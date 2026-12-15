"""De una lista de URL a un EPUB entregado. Lo comparten la CLI y el servidor.

El orden importa y no es casual: primero se extrae **todo** y solo después se
envía. Así, si el tercer artículo de un volumen no se puede bajar, el fallo
aparece antes de haber mandado nada y no se queda el envío a medias.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import cover as cover_mod
from . import epub, extract, images, send
from .config import Config, log_path, state_dir

Progress = Callable[[str], None]


@dataclass(slots=True)
class Book:
    """El EPUB ya montado, con lo que hace falta para entregarlo."""

    data: bytes
    filename: str
    title: str
    author: str
    chapters: list[epub.Chapter] = field(default_factory=list)
    articles: list[extract.Article] = field(default_factory=list)

    @property
    def chars(self) -> int:
        return sum(article.chars for article in self.articles)


def build(
    urls: list[str],
    cfg: Config,
    *,
    title: str = "",
    author: str = "",
    force_js: bool = False,
    allow_js: bool = True,
    want_cover: bool | None = None,
    on_progress: Progress | None = None,
) -> Book:
    """Extrae, limpia, ilustra y empaqueta. No envía ni escribe nada.

    Cada entrada es una URL http(s) o la ruta de un fichero local
    (`.md`/`.html`/`.txt`); se pueden mezclar en un mismo volumen.
    """
    say = on_progress or (lambda _message: None)
    if not urls:
        raise ValueError("No se ha pasado ninguna URL o fichero")

    # Un EPUB local se entrega tal cual (reconstruirlo rompería portada,
    # índice y fuentes): por eso no puede mezclarse con otras entradas.
    if any(Path(u).expanduser().suffix.lower() == ".epub" for u in urls):
        if len(urls) != 1:
            raise ValueError(
                "Un fichero .epub se envía tal cual y no se puede mezclar "
                "con URLs ni otros ficheros en el mismo volumen"
            )
        ruta = Path(urls[0]).expanduser()
        meta = extract.read_epub_metadata(ruta)
        data = ruta.read_bytes()
        say(f"EPUB leído tal cual: {len(data) / 1024:.0f} kB (sin reconstruir)")
        return Book(
            data=data,
            filename=ruta.name,
            title=title or meta.get("title") or extract._title_from_name(ruta),
            author=author or meta.get("author", ""),
            chapters=[],
            articles=[],
        )

    articulos: list[extract.Article] = []
    for url in urls:
        if len(urls) > 1:
            say(f"— {url}")
        if Path(url).expanduser().is_file():
            articulo = extract.article_from_file(url, cfg)
        else:
            articulo = extract.extract_article(
                url, cfg, force_js=force_js, allow_js=allow_js, on_progress=say
            )
        if cfg.embed_images:
            articulo.html, articulo.images = images.embed(
                articulo.html,
                base_url=articulo.url,
                max_width=cfg.image_max_width,
                grayscale=cfg.image_grayscale,
                user_agent=cfg.user_agent,
                timeout=cfg.timeout,
                allow_private=cfg.allow_private_urls,
            )
            if articulo.images:
                say(f"Imágenes incrustadas: {len(articulo.images)}")
        else:
            articulo.html = _strip_images(articulo.html)
        articulos.append(articulo)

    capitulos = [
        epub.Chapter(
            title=articulo.title,
            html=articulo.html,
            author=articulo.author,
            site=articulo.site or articulo.domain,
            date=articulo.display_date(),
            url=articulo.url,
            images=articulo.images,
        )
        for articulo in articulos
    ]

    primero = articulos[0]
    # Un volumen de varias URL no tiene un título propio; se compone uno.
    if not title:
        title = (
            primero.title
            if len(articulos) == 1
            else f"{len(articulos)} artículos · {datetime.now():%d/%m/%Y}"
        )
    if not author:
        author = primero.display_author() if len(articulos) == 1 else "web2kindle"

    portada = None
    if cfg.make_cover if want_cover is None else want_cover:
        say("Dibujando la portada")
        portada = cover_mod.render(
            title,
            author=author if author != primero.site else "",
            source=primero.site or primero.domain,
            date=primero.display_date(),
        )

    idioma = primero.language or cfg.language or "es"
    data = epub.build(
        capitulos,
        title=title,
        author=author,
        language=idioma,
        css=_stylesheet(cfg, say),
        cover=portada,
        source_url=primero.url,
        description=f"Origen: {primero.url} · Recuperado el {datetime.now():%d/%m/%Y %H:%M}",
    )
    say(f"EPUB de {len(data) / 1024:.0f} kB ({sum(a.chars for a in articulos)} caracteres)")

    return Book(
        data=data,
        filename=f"{epub.slugify(title)}.epub",
        title=title,
        author=author,
        chapters=capitulos,
        articles=articulos,
    )


def _stylesheet(cfg: Config, say: Progress) -> str:
    """La hoja de serie, salvo que CSS_FILE apunte a otra."""
    if cfg.css_file:
        try:
            return Path(cfg.css_file).expanduser().read_text(encoding="utf-8")
        except OSError as exc:
            say(f"No se pudo leer CSS_FILE ({exc}); se usa la hoja de serie")
    return epub.default_css(justify=cfg.justify)


def _strip_images(html: str) -> str:
    """Quita las imágenes cuando EMBED_IMAGES=0: remotas no valen en un EPUB."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for img in soup.find_all("img"):
        img.decompose()
    for figure in soup.find_all("figure"):
        if not figure.get_text(strip=True):
            figure.decompose()
    body = soup.body
    return (body.decode_contents() if body else soup.decode()).strip()


# ------------------------------------------------------------------- entrega
def deliver_email(book: Book, cfg: Config, *, on_progress: Progress | None = None) -> None:
    say = on_progress or (lambda _message: None)
    say(f"Enviando «{book.title}» a {cfg.kindle_addr}")
    send.send(book.data, book.filename, subject=book.title, cfg=cfg)
    say("Correo entregado al servidor SMTP")


def save_azw3(book: Book, cfg: Config, *, on_progress: Progress | None = None) -> Path:
    """Convierte a AZW3 para copiar por USB. Es lo único que necesita Calibre.

    `ebook-convert` es una dependencia opcional a propósito: solo hace falta
    para el modo local, y no tenerlo no debería impedir enviar por correo.
    """
    say = on_progress or (lambda _message: None)
    if not shutil.which("ebook-convert"):
        raise RuntimeError(
            "El modo local necesita `ebook-convert`, de Calibre, que no está instalado.\n"
            "   En Debian/Ubuntu/Mint: sudo apt install calibre"
        )
    cfg.local_dir.mkdir(parents=True, exist_ok=True)
    # Temporal con nombre único: dos trabajos en paralelo no se pisan.
    origen = cfg.local_dir / f".{Path(book.filename).stem}-{uuid.uuid4().hex[:8]}.epub"
    destino = cfg.local_dir / Path(book.filename).with_suffix(".azw3")
    for n in range(2, 1000):
        if not destino.exists():
            break
        destino = cfg.local_dir / f"{Path(book.filename).stem}-{n}.azw3"
    say(f"Convirtiendo a AZW3 → {destino}")
    try:
        origen.write_bytes(book.data)
        resultado = subprocess.run(
            ["ebook-convert", str(origen), str(destino),
             "--output-profile", cfg.output_profile],
            capture_output=True,
            text=True,
            timeout=600,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ebook-convert tardó más de 600 s y se canceló") from exc
    finally:
        origen.unlink(missing_ok=True)
    if resultado.returncode != 0:
        cola = (resultado.stderr or resultado.stdout).strip().splitlines()
        destino.unlink(missing_ok=True)
        raise RuntimeError("ebook-convert falló: " + (cola[-1] if cola else "sin detalle"))
    return destino


def log(url: str, outcome: str) -> None:
    """Una línea por operación: los fallos del lado de Amazon son silenciosos."""
    try:
        state_dir().mkdir(parents=True, exist_ok=True)
        fd = os.open(log_path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().astimezone().isoformat()}\t{url}\t{outcome}\n")
    except OSError:
        pass                                       # el registro nunca debe romper un envío
