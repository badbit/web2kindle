"""La línea de órdenes de web2kindle.

Se conservan las opciones de la versión anterior en bash para que los guiones,
la extensión y el bookmarklet que ya funcionaban sigan funcionando. Lo único
que cambia de sentido es `--cover`: ahora la portada se genera por omisión, y
lo que hay es `--no-cover` para quitarla.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import sys
from pathlib import Path

from . import __version__
from .browser import BrowserError
from .config import Config, ConfigError, config_path, log_path
from .extract import ExtractError
from .pipeline import build, deliver_email, log, save_azw3
from .send import SendError

# Sin color cuando la salida no es un terminal: el servidor local captura la
# salida de error y los códigos ANSI acabarían dentro de su registro.
if sys.stderr.isatty():
    _AZUL, _AMARILLO, _ROJO, _OFF = "\033[1;34m", "\033[1;33m", "\033[1;31m", "\033[0m"
else:
    _AZUL = _AMARILLO = _ROJO = _OFF = ""


def info(message: str) -> None:
    print(f"{_AZUL}==>{_OFF} {message}", file=sys.stderr)


def warn(message: str) -> None:
    print(f"{_AMARILLO}!!{_OFF} {message}", file=sys.stderr)


def fail(message: str) -> int:
    print(f"{_ROJO}xx{_OFF} {message}", file=sys.stderr)
    return 1


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="web2kindle",
        description="Convierte páginas web a EPUB legible y las manda al Kindle.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"Configuración: {config_path()}\nRegistro: {log_path()}",
    )
    p.add_argument(
        "urls", nargs="*", metavar="URL|FICHERO",
        help="direcciones http(s) y/o ficheros locales .md, .html, .htm, .txt",
    )

    salida = p.add_argument_group("modos de salida")
    salida.add_argument(
        "--local", action="store_true", help="genera AZW3 en LOCAL_DIR, sin enviar (USB)"
    )
    salida.add_argument("--both", action="store_true", help="envía y además guarda el AZW3")
    salida.add_argument(
        "--no-send",
        dest="no_send",
        action="store_true",
        help="solo genera el EPUB y dice dónde quedó (para revisarlo)",
    )
    salida.add_argument(
        "-o", "--output", metavar="RUTA", help="guarda el EPUB donde se diga, sin enviar"
    )

    contenido = p.add_argument_group("contenido")
    contenido.add_argument("-t", "--title", default="", help="título (por omisión, el detectado)")
    contenido.add_argument("-a", "--author", default="", help="autor (por omisión, el detectado)")
    contenido.add_argument(
        "--bundle", action="store_true", help="varias URL en un solo EPUB (comportamiento normal)"
    )
    contenido.add_argument("--individual", action="store_true", help="un archivo por URL")
    contenido.add_argument(
        "--js", action="store_true", help="fuerza el renderizado con navegador"
    )
    contenido.add_argument(
        "--no-js", dest="no_js", action="store_true", help="prohíbe el renderizado"
    )
    contenido.add_argument(
        "--cover", dest="cover", action="store_true", default=None, help="fuerza la portada"
    )
    contenido.add_argument(
        "--no-cover", dest="cover", action="store_false", help="sin portada generada"
    )

    otros = p.add_argument_group("otros")
    otros.add_argument("--config", metavar="RUTA", help="usa otro fichero de configuración")
    otros.add_argument(
        "--init-config", action="store_true", help="crea la configuración inicial y termina"
    )
    otros.add_argument(
        "--bookmarklet", action="store_true", help="imprime el bookmarklet ya configurado"
    )
    otros.add_argument("--check", action="store_true", help="comprueba la instalación y termina")
    otros.add_argument("-V", "--version", action="version", version=f"web2kindle {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)

    if args.init_config:
        return init_config()

    try:
        cfg = Config.load(args.config, required=True)
    except ConfigError as exc:
        return fail(str(exc))

    cfg_path = Path(args.config) if args.config else config_path()
    if args.check:
        return check(cfg, cfg_path)
    if args.bookmarklet:
        return bookmarklet(cfg, cfg_path)

    if not args.urls:
        parser().print_help()
        return 1
    for url in args.urls:
        if url.lower().startswith(("http://", "https://")):
            continue
        if Path(url).expanduser().is_file():
            continue
        return fail(f"No parece una URL ni un fichero existente: {url}")

    if error := _error_combinaciones(args):
        return fail(error)

    modo = "send"
    if args.output or args.no_send:
        modo = "none"
    elif args.both:
        modo = "both"
    elif args.local:
        modo = "local"

    if modo in ("send", "both"):
        try:
            cfg.require_send()
        except ConfigError as exc:
            return fail(str(exc))
        if aviso := cfg.kindle_warning:
            warn(aviso)

    # Por omisión, varias URL forman un solo volumen con índice; --individual
    # las separa en un archivo por cada una.
    grupos = [[u] for u in args.urls] if args.individual else [args.urls]

    fallos = 0
    for grupo in grupos:
        try:
            fallos += procesar(grupo, cfg, args, modo) or 0
        except (ExtractError, BrowserError, SendError, ConfigError, RuntimeError,
                OSError, ValueError) as exc:
            fallos += 1
            log(" ".join(grupo), f"ERROR: {exc}".replace("\n", " ")[:200])
            fail(str(exc))
    return 1 if fallos else 0


def _error_combinaciones(args) -> str:
    """Opciones que se contradicen: mejor un error claro que precedencia muda."""
    modos = []
    if args.local:
        modos.append("--local")
    if args.both:
        modos.append("--both")
    if args.no_send or args.output:
        modos.append("--no-send/-o")
    if len(modos) > 1:
        return f"{', '.join(modos)} son excluyentes entre sí"
    if args.bundle and args.individual:
        return "--bundle y --individual se contradicen"
    if args.individual and len(args.urls) > 1 and (args.title or args.author):
        return (
            "--title/--author no aplican con --individual y varias URL "
            "(se pondría el mismo título a todos y se sobrescribirían)"
        )
    if args.no_js and args.js:
        return "--js y --no-js se contradicen"
    if args.js and len(args.urls) > 1:
        return "--js admite una sola URL cada vez"
    if args.js and not args.urls[0].lower().startswith(("http://", "https://")):
        return "--js solo tiene sentido con URLs http(s), no con ficheros locales"
    if len(args.urls) > 1 and any(
        u.lower().endswith(".epub") for u in args.urls
    ):
        return "Un fichero .epub se envía tal cual y no se puede mezclar con otras entradas"
    return ""


def _unique_path(destino: Path) -> Path:
    """Si el nombre automático ya existe, añade -2, -3… en vez de sobrescribir."""
    if not destino.exists():
        return destino
    for n in range(2, 1000):
        candidato = destino.with_name(f"{destino.stem}-{n}{destino.suffix}")
        if not candidato.exists():
            return candidato
    return destino


def procesar(urls: list[str], cfg: Config, args, modo: str) -> int:
    libro = build(
        urls,
        cfg,
        title=args.title,
        author=args.author,
        force_js=args.js,
        allow_js=not args.no_js,
        want_cover=args.cover,
        on_progress=info,
    )

    if modo == "none":
        destino = Path(args.output) if args.output else Path.cwd() / libro.filename
        explicito = bool(args.output) and not destino.is_dir()
        if destino.is_dir():
            destino = destino / libro.filename
        if not explicito:
            destino = _unique_path(destino)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(libro.data)
        info("EPUB generado (sin enviar):")
        print(destino)
        log(" ".join(urls), "generado")
        return 0

    if modo == "local":
        destino = save_azw3(libro, cfg, on_progress=info)
        print(destino)
        log(" ".join(urls), "local")
        return 0

    deliver_email(libro, cfg, on_progress=info)
    log(" ".join(urls), "enviado")
    warn(
        f"Si no aparece en el Kindle, comprueba que {cfg.from_addr} está en la lista de "
        "correos aprobados de Amazon: los descarta en silencio."
    )
    if modo == "both":
        try:
            destino = save_azw3(libro, cfg, on_progress=info)
        except Exception as exc:    # el correo ya salió: no es un fallo total
            warn(f"El correo ya se envió, pero no se pudo guardar el AZW3: {exc}")
            log(" ".join(urls), "enviado (falló AZW3 local)")
            return 1
        print(destino)
        log(" ".join(urls), "local")
    return 0


# ------------------------------------------------------------------ auxiliares
def init_config() -> int:
    """Crea `~/.config/web2kindle/config` a partir de la plantilla."""
    destino = config_path()
    if destino.exists():
        info(f"Ya existe {destino}; no se toca.")
        return 0

    from importlib import resources

    plantilla = resources.files("web2kindle.assets").joinpath("config.example").read_text("utf-8")
    plantilla = plantilla.replace("SERVER_TOKEN=cambia_esto", f"SERVER_TOKEN={_token()}")
    if chrome := _find_chrome():
        plantilla = plantilla.replace("CHROME_BIN=/usr/bin/google-chrome", f"CHROME_BIN={chrome}")

    destino.parent.mkdir(parents=True, exist_ok=True)
    # 0600 desde la creación: la plantilla ya lleva el token del servidor.
    try:
        fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        info(f"Ya existe {destino}; no se toca.")
        return 0
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(plantilla)
    info(f"Configuración creada en {destino} (permisos 0600)")
    warn("Edítala: hacen falta SMTP_USER, SMTP_PASS, FROM_ADDR y KINDLE_ADDR.")
    return 0


def _token() -> str:
    return secrets.token_urlsafe(24)


def _find_chrome() -> str:
    from .browser import find_chrome

    return find_chrome()


def bookmarklet(cfg: Config, path: Path | None = None) -> int:
    if not cfg.server_token or cfg.server_token == "cambia_esto":
        return fail(f"SERVER_TOKEN no está configurado en {path or config_path()}")
    token_js = json.dumps(cfg.server_token)      # cadena JS segura, con escapes
    print(
        f"javascript:(()=>{{fetch('http://127.0.0.1:{cfg.server_port}/send',{{method:'POST',"
        "headers:{'Content-Type':'text/plain'},"
        f"body:JSON.stringify({{url:location.href,token:{token_js}}})}})"
        ".then(r=>r.ok?alert('Aceptado: convirtiendo y enviando')"
        ":r.text().then(t=>alert('Error: '+t)),"
        "e=>alert('Error: '+e));})()"
    )
    return 0


def check(cfg: Config, path: Path | None = None) -> int:
    """Diagnóstico rápido: qué hay, qué falta y qué queda por configurar."""
    problemas = 0
    path = path or config_path()

    print(f"web2kindle {__version__}")
    print(f"  configuración   {path}")

    for modulo, etiqueta in (("trafilatura", "trafilatura"), ("PIL", "Pillow"), ("bs4", "bs4")):
        try:
            __import__(modulo)
            print(f"  {etiqueta:15} ok")
        except ImportError:
            print(f"  {etiqueta:15} FALTA")
            problemas += 1

    chrome = _find_chrome()
    print(f"  navegador       {chrome or 'no encontrado (--js no funcionará)'}")
    convertidor = shutil.which("ebook-convert")
    print(f"  ebook-convert   {convertidor or 'no encontrado (--local no funcionará)'}")

    faltan = [
        nombre
        for nombre, valor in (
            ("SMTP_HOST", cfg.smtp_host),
            ("SMTP_USER", cfg.smtp_user),
            ("SMTP_PASS", cfg.smtp_pass),
            ("FROM_ADDR", cfg.from_addr),
            ("KINDLE_ADDR", cfg.kindle_addr),
        )
        if not valor or valor.startswith("tu_") or valor == "cambia_esto"
    ]
    if faltan:
        print(f"  envío           SIN CONFIGURAR: {', '.join(faltan)}")
        problemas += 1
    else:
        print(f"  envío           {cfg.from_addr} → {cfg.kindle_addr}")
    if aviso := cfg.kindle_warning:
        print(f"  aviso           {aviso}")

    if os.access(path, os.R_OK):
        modo = path.stat().st_mode & 0o777
        if modo & 0o077:
            print(f"  permisos        {modo:03o}: lleva la contraseña, debería ser 600")
            problemas += 1

    return 1 if problemas else 0


if __name__ == "__main__":
    raise SystemExit(main())
