"""Portada tipográfica dibujada con Pillow.

Sin ella, el Kindle usa como miniatura lo primero que encuentre —en la versión
anterior de web2kindle, un render de la primera página— y en la biblioteca los
artículos se ven todos iguales y sin título legible.

El diseño está pensado para tinta electrónica, que es el peor caso: papel
crema, tinta casi negra, dos filetes y nada más. Ni degradados, ni color, ni
imágenes de fondo: en escala de grises se convierten en manchas y en la rejilla
de la biblioteca no se distingue nada.
"""

from __future__ import annotations

from io import BytesIO

# 3:4, la proporción que espera la biblioteca del Kindle. Con 1200 px de ancho
# la miniatura se ve nítida en un Paperwhite y el JPEG pesa unos 90 kB.
SIZE = (1200, 1600)

PAPEL = (246, 243, 236)
TINTA = (24, 24, 24)
FILETE = (128, 128, 128)
SECUNDARIO = (92, 92, 92)

_SERIF = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    "/usr/share/fonts/TTF/DejaVuSerif.ttf",
    "/System/Library/Fonts/Supplemental/Georgia.ttf",
    "C:/Windows/Fonts/georgia.ttf",
)
_SERIF_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
    "/usr/share/fonts/TTF/DejaVuSerif-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
    "C:/Windows/Fonts/georgiab.ttf",
)
_SANS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


def render(
    title: str,
    *,
    author: str = "",
    source: str = "",
    date: str = "",
    size: tuple[int, int] = SIZE,
) -> bytes:
    """Dibuja la portada y la devuelve en JPEG."""
    from PIL import Image, ImageDraw

    ancho, alto = size
    imagen = Image.new("RGB", size, PAPEL)
    lienzo = ImageDraw.Draw(imagen)

    margen = int(ancho * 0.10)
    util = ancho - 2 * margen

    # Marco: un hilo fino muy metido, que da empaque sin robar sitio.
    hilo = int(margen * 0.45)
    lienzo.rectangle(
        [hilo, hilo, ancho - hilo, alto - hilo],
        outline=FILETE,
        width=2,
    )

    fuente_sello = _font(_SANS, int(ancho * 0.026))
    fuente_autor = _font(_SERIF, int(ancho * 0.038))
    fuente_pie = _font(_SANS, int(ancho * 0.026))

    # --- cabecera: el medio, espaciado como una versalita ------------------
    y = int(alto * 0.13)
    if source:
        sello = _tracked(source.upper()[:38])
        lienzo.text(
            (ancho / 2, y), sello, font=fuente_sello, fill=SECUNDARIO, anchor="mm"
        )
    y += int(alto * 0.035)
    lienzo.rectangle([margen, y, ancho - margen, y + 3], fill=TINTA)

    # --- título y autor, centrados en el hueco entre los dos filetes --------
    #
    # Se compone el bloque antes de dibujarlo y se centra a ojo tipográfico
    # (un pelín por encima del centro geométrico, que es donde el ojo lo
    # espera). Sin esto, un titular de dos palabras deja media portada vacía.
    y_pie = int(alto * 0.86)
    hueco_alto = y_pie - y
    fuente_titulo, lineas = _fit_title(lienzo, title, util, ancho)
    interlineado = int(fuente_titulo.size * 1.22)
    lineas_autor = _wrap(lienzo, author, fuente_autor, util)[:2] if author else []
    salto_autor = int(fuente_autor.size * 1.35)

    bloque = len(lineas) * interlineado
    if lineas_autor:
        bloque += int(alto * 0.025) + len(lineas_autor) * salto_autor

    y += max(int(alto * 0.06), (hueco_alto - bloque) // 2 - int(alto * 0.03))

    for linea in lineas:
        lienzo.text((margen, y), linea, font=fuente_titulo, fill=TINTA)
        y += interlineado

    if lineas_autor:
        y += int(alto * 0.025)
        for linea in lineas_autor:
            lienzo.text((margen, y), linea, font=fuente_autor, fill=SECUNDARIO)
            y += salto_autor

    # --- pie: filete, fecha a la izquierda y firma a la derecha -------------
    lienzo.rectangle([margen, y_pie, ancho - margen, y_pie + 2], fill=FILETE)
    y_texto = y_pie + int(alto * 0.022)
    if date:
        lienzo.text((margen, y_texto), date, font=fuente_pie, fill=SECUNDARIO)
    lienzo.text(
        (ancho - margen, y_texto), "web2kindle", font=fuente_pie, fill=SECUNDARIO, anchor="ra"
    )

    buf = BytesIO()
    imagen.save(buf, format="JPEG", quality=88, optimize=True)
    return buf.getvalue()


# --------------------------------------------------------------- tipografía
def _font(candidates: tuple[str, ...], size: int):
    """Carga la primera tipografía disponible; si no hay ninguna, la de Pillow.

    El respaldo no es un adorno: en un contenedor mínimo puede no haber ni una
    sola fuente instalada, y la portada no puede ser el motivo de que falle una
    conversión entera.
    """
    from PIL import ImageFont

    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)   # Pillow >= 10.1 sabe escalarla
    except (TypeError, OSError):
        return ImageFont.load_default()


def _fit_title(draw, title: str, max_width: int, ancho: int):
    """Busca el cuerpo más grande con el que el título quepa en 7 líneas."""
    title = (title or "").strip() or "Sin título"
    for factor in (0.082, 0.072, 0.064, 0.056, 0.048, 0.042, 0.036):
        fuente = _font(_SERIF_BOLD, int(ancho * factor))
        lineas = _wrap(draw, title, fuente, max_width)
        if len(lineas) <= 7:
            return fuente, lineas
    return fuente, lineas[:7]


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    """Parte el texto midiendo con la tipografía real, no contando letras."""
    palabras = (text or "").split()
    if not palabras:
        return []
    lineas: list[str] = []
    actual = palabras[0]
    for palabra in palabras[1:]:
        prueba = f"{actual} {palabra}"
        if draw.textlength(prueba, font=font) <= max_width:
            actual = prueba
        else:
            lineas.append(actual)
            actual = palabra
    lineas.append(actual)
    return lineas


def _tracked(text: str) -> str:
    """Mete un espacio fino entre letras: el truco de versalita de toda la vida."""
    return "\u2009".join(text)
