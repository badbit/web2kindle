"""Descarga y prepara las imágenes que viajan dentro del EPUB.

Un EPUB no puede apuntar a imágenes remotas: en el Kindle no hay red cuando se
lee y el fichero dejaría de ser autónomo. Así que o la imagen entra en el zip o
se quita del documento; un `src` que no resuelve se ve como un hueco roto.

Todo se recodifica con Pillow a JPEG (o PNG si tiene transparencia) y se reduce
al ancho de pantalla útil. Eso arregla de paso el problema del WebP y del AVIF,
que los Kindle antiguos no saben mostrar, sin depender de que los convierta
Amazon al recibir el correo.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from io import BytesIO

from bs4 import BeautifulSoup

MAX_IMAGES = 60
MAX_BYTES = 12 * 1024 * 1024          # una sola imagen no debería pasar de aquí
MAX_PIXELS = 30_000_000               # tras descomprimir: una PNG pequeña puede ser enorme
MAX_HEIGHT = 30_000

# El tipo lleva barra (`image/png`) y detrás puede venir cualquier parámetro
# antes del `;base64`, así que ni el tipo ni los parámetros se pueden acotar.
_DATA_URI_RE = re.compile(r"^data:(?P<mime>[^,;]*)(?P<params>(?:;[^,;]+)*),(?P<data>.*)$", re.S)


@dataclass(slots=True)
class Image:
    """Una imagen lista para entrar en el zip."""

    name: str                          # nombre dentro del EPUB, p. ej. img-1a2b.jpg
    data: bytes
    media_type: str

    @property
    def size(self) -> int:
        return len(self.data)


def embed(
    html: str,
    *,
    base_url: str = "",
    max_width: int = 1200,
    grayscale: bool = False,
    user_agent: str = "",
    timeout: float = 20.0,
    workers: int = 8,
    allow_private: bool = False,
) -> tuple[str, list[Image]]:
    """Baja las imágenes del fragmento y reescribe los `src` al nombre local.

    Lo que no se pueda descargar o abrir se elimina del documento: mejor un
    artículo sin una foto que un EPUB que el lector marca como defectuoso.
    """
    if not html or "<img" not in html:
        return html, []

    soup = BeautifulSoup(html, "html.parser")
    etiquetas = soup.find_all("img")

    fuentes: list[str] = []
    for img in etiquetas:
        src = (img.get("src") or "").strip()
        if src and src not in fuentes:
            fuentes.append(src)
    fuentes = fuentes[:MAX_IMAGES]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        resultados = pool.map(
            lambda src: (
                src,
                _one(src, max_width=max_width, grayscale=grayscale,
                     user_agent=user_agent, timeout=timeout,
                     allow_private=allow_private),
            ),
            fuentes,
        )
        conseguidas = {src: img for src, img in resultados if img is not None}

    for img in etiquetas:
        asset = conseguidas.get((img.get("src") or "").strip())
        if asset is None:
            img.decompose()
        else:
            img["src"] = asset.name

    # Un `figure` que se ha quedado sin imagen y sin pie no pinta nada.
    for figure in soup.find_all("figure"):
        if not figure.find("img") and not figure.get_text(strip=True):
            figure.decompose()

    unicas = {img.name: img for img in conseguidas.values()}
    body = soup.body
    return (body.decode_contents() if body else soup.decode()).strip(), list(unicas.values())


def _one(src: str, *, max_width: int, grayscale: bool, user_agent: str, timeout: float,
         allow_private: bool = False):
    try:
        raw = _read(src, user_agent=user_agent, timeout=timeout,
                    allow_private=allow_private)
        if not raw or len(raw) > MAX_BYTES:
            return None
        return _process(raw, src, max_width=max_width, grayscale=grayscale)
    except Exception:
        # Red, formato desconocido, imagen truncada: da igual el motivo, la
        # imagen se queda fuera y el artículo sigue adelante.
        return None


def _read_local(path_str: str) -> bytes:
    """Lee una imagen del disco (ficheros locales), con el mismo tope de tamaño."""
    from pathlib import Path

    ruta = Path(urllib.parse.unquote(path_str)).expanduser()
    if not ruta.is_file():
        return b""
    with ruta.open("rb") as fh:
        return fh.read(MAX_BYTES + 1)


def _read(src: str, *, user_agent: str, timeout: float, allow_private: bool = False) -> bytes:
    if src.startswith("file://"):
        return _read_local(urllib.parse.urlsplit(src).path)
    if src.startswith("data:"):
        match = _DATA_URI_RE.match(src)
        if not match:
            return b""
        payload = match.group("data")
        if len(payload) > MAX_BYTES * 4 // 3 + 16:   # ya decodificada no cabría
            return b""
        try:
            if ";base64" in (match.group("params") or "").lower():
                return base64.b64decode(payload)
            return urllib.parse.unquote_to_bytes(payload)
        except (binascii.Error, ValueError):
            return b""
    if "://" not in src:                 # ruta relativa a un fichero local
        return _read_local(src)

    from . import net

    request = urllib.request.Request(
        src, headers={"User-Agent": user_agent or "web2kindle", "Accept": "image/*,*/*;q=0.8"}
    )
    with net.open_url(request, timeout=timeout, allow_private=allow_private) as response:
        return response.read(MAX_BYTES + 1)


def _process(raw: bytes, src: str, *, max_width: int, grayscale: bool) -> Image | None:
    from PIL import Image as PILImage
    from PIL import ImageOps

    PILImage.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        opened = PILImage.open(BytesIO(raw))
    except Exception:                    # incluye DecompressionBombError
        return None
    with opened as image:
        # Antes de cargar: el tamaño declarado ya delata la bomba (12 MB
        # comprimidos pueden declarar cientos de megapíxeles).
        if image.width * image.height > MAX_PIXELS or image.height > MAX_HEIGHT:
            return None
        image.load()
        image = ImageOps.exif_transpose(image) or image

        # Los iconos y los separadores de un píxel no son contenido.
        if image.width < 32 or image.height < 32:
            return None

        transparente = image.mode in ("RGBA", "LA") or (
            image.mode == "P" and "transparency" in image.info
        )
        if max_width and image.width > max_width:
            alto = max(1, round(image.height * max_width / image.width))
            image = image.resize((max_width, alto), PILImage.LANCZOS)

        buf = BytesIO()
        if transparente and not grayscale:
            image.convert("RGBA").save(buf, format="PNG", optimize=True)
            media_type, extension = "image/png", ".png"
        else:
            modo = "L" if grayscale else "RGB"
            image.convert(modo).save(buf, format="JPEG", quality=82, optimize=True)
            media_type, extension = "image/jpeg", ".jpg"

    data = buf.getvalue()
    if not data:
        return None
    # El nombre sale de la URL: la misma imagen repetida en el artículo viaja
    # una sola vez dentro del zip.
    digest = hashlib.sha1(src.encode("utf-8", "replace")).hexdigest()[:12]
    return Image(name=f"img-{digest}{extension}", data=data, media_type=media_type)
