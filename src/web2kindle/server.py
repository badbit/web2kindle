"""Endpoint local para disparar web2kindle desde el navegador.

Escucha solo en 127.0.0.1 y exige un token compartido, de modo que ninguna
página abierta pueda mandar documentos al Kindle por su cuenta. La conversión
tarda decenas de segundos, así que se responde 202 en cuanto se acepta la
petición y el trabajo sigue en un hilo aparte.

El contrato HTTP es el mismo que en la versión anterior —`POST /send` con
`{url, token, modo}` y `GET /health`— para que el bookmarklet y la extensión
que ya estaban instalados sigan funcionando sin tocar nada. Lo que cambia por
dentro es que ya no se lanza un subproceso por artículo: se llama a la
biblioteca directamente, así que no hay que pagar un arranque de intérprete ni
volver a leer la configuración en cada envío.
"""

from __future__ import annotations

import json
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__
from .config import Config, ConfigError, config_path
from .pipeline import build, deliver_email, log, save_azw3

MAX_BODY = 8192
MODOS = {"", "send", "local", "both", "js"}


class Estado:
    """Contabilidad de los trabajos, para que /health diga algo útil."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.pendientes = 0
        self.ok = 0
        self.error = 0
        self.ultimo: dict | None = None

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "estado": "activo",
                "version": __version__,
                "pendientes": self.pendientes,
                "ok": self.ok,
                "error": self.error,
                "ultimo": self.ultimo,
            }


ESTADO = Estado()


def run_job(url: str, modo: str, cfg: Config) -> None:
    """Convierte y entrega un artículo. Se ejecuta en su propio hilo."""
    with ESTADO.lock:
        ESTADO.pendientes += 1
    empezado = time.time()
    detalle = ""
    ok = False
    try:
        libro = build(
            [url],
            cfg,
            force_js=(modo == "js"),
            on_progress=lambda mensaje: print(f"    {mensaje}", flush=True),
        )
        if modo == "local":
            detalle = str(save_azw3(libro, cfg))
        else:
            deliver_email(libro, cfg)
            detalle = libro.title
            if modo == "both":
                detalle = f"{libro.title} → {save_azw3(libro, cfg)}"
        ok = True
        log(url, modo or "enviado")
    except Exception as exc:                      # noqa: BLE001 - el hilo no debe morir
        detalle = str(exc).replace("\n", " ")[:300]
        log(url, f"ERROR: {detalle}")

    segundos = round(time.time() - empezado, 1)
    with ESTADO.lock:
        ESTADO.pendientes -= 1
        if ok:
            ESTADO.ok += 1
        else:
            ESTADO.error += 1
        ESTADO.ultimo = {"url": url, "ok": ok, "detalle": detalle, "segundos": segundos}
    print(f"[{'ok' if ok else 'ERROR'}] {url} ({segundos}s) {detalle}", flush=True)


class Handler(BaseHTTPRequestHandler):
    server_version = f"web2kindle/{__version__}"
    protocol_version = "HTTP/1.1"
    cfg: Config                                    # lo inyecta main()

    # --- utilidades de respuesta ------------------------------------------
    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")

    def reply(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args) -> None:
        pass                                       # los trabajos ya se registran

    # --- rutas -------------------------------------------------------------
    def do_OPTIONS(self) -> None:
        # Sin esto, un POST con Content-Type application/json falla en el
        # preflight antes de llegar a la comprobación del token.
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self.reply(200, {**ESTADO.snapshot(), "puerto": self.cfg.server_port})
            return
        if parsed.path == "/send":
            params = parse_qs(parsed.query)
            self.handle_send(
                params.get("url", [""])[0],
                params.get("token", [""])[0],
                params.get("modo", [""])[0],
            )
            return
        self.reply(404, {"error": "ruta desconocida"})

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/send":
            self.reply(404, {"error": "ruta desconocida"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            self.reply(400, {"error": "cuerpo vacío o demasiado grande"})
            return
        raw = self.rfile.read(length)
        try:
            # El bookmarklet manda text/plain para evitar el preflight, pero el
            # contenido es JSON en los dos casos.
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.reply(400, {"error": "JSON inválido"})
            return
        if not isinstance(data, dict):
            self.reply(400, {"error": "se esperaba un objeto JSON"})
            return
        self.handle_send(
            str(data.get("url") or ""),
            str(data.get("token") or ""),
            str(data.get("modo") or ""),
        )

    def handle_send(self, url: str, token: str, modo: str) -> None:
        if not secrets.compare_digest(token, self.cfg.server_token):
            self.reply(401, {"error": "token inválido"})
            return
        if not re.match(r"^https?://[^\s]+$", url):
            self.reply(400, {"error": "URL inválida"})
            return
        if modo not in MODOS:
            self.reply(400, {"error": f"modo desconocido: {modo}"})
            return

        threading.Thread(
            target=run_job, args=(url, modo, self.cfg), daemon=True
        ).start()
        self.reply(202, {"estado": "aceptado", "url": url, "modo": modo or "send"})


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="web2kindle-server",
        description="Endpoint local en 127.0.0.1 para el bookmarklet y la extensión.",
    )
    parser.add_argument("--config", metavar="RUTA", help="otro fichero de configuración")
    parser.add_argument("--port", type=int, help="sobrescribe SERVER_PORT")
    args = parser.parse_args(argv)

    try:
        cfg = Config.load(args.config, required=True)
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1

    if not cfg.server_token or cfg.server_token == "cambia_esto":
        print(
            "SERVER_TOKEN no está configurado. Genera uno con:\n"
            '  python3 -c "import secrets; print(secrets.token_urlsafe(24))"\n'
            f"y ponlo en {config_path()}",
            file=sys.stderr,
        )
        return 1
    if args.port:
        cfg.server_port = args.port

    Handler.cfg = cfg
    servidor = ThreadingHTTPServer(("127.0.0.1", cfg.server_port), Handler)
    print(f"web2kindle escuchando en http://127.0.0.1:{cfg.server_port}", flush=True)
    print("Bookmarklet: web2kindle --bookmarklet", flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nParando", flush=True)
        servidor.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
