"""Renderizado con Chrome cuando la página monta el texto con JavaScript.

Se habla el protocolo DevTools (CDP) directamente por WebSocket, con un cliente
mínimo escrito aquí mismo. Es más código que llamar a `--dump-dom`, pero compra
tres cosas que ese atajo no da y que son justo las que fallan en la web actual:

* **Shadow DOM.** `--dump-dom` serializa el DOM claro y nada más. Los sitios
  hechos con componentes web (MSN es el ejemplo de manual) guardan el artículo
  dentro de `shadowRoot`, así que el volcado sale con el titular y poco más.
  Aquí se recorren los `shadowRoot` y se copia su contenido al documento antes
  de serializarlo.
* **Imágenes con carga diferida.** Se baja la página en varios saltos para que
  los observadores de intersección disparen y las imágenes reales sustituyan a
  sus marcadores.
* **Saber cuándo parar.** En lugar de un tiempo fijo se espera a que la
  cantidad de texto deje de crecer, que es lo que de verdad indica que la
  página terminó de montarse.

Y no añade ninguna dependencia: el WebSocket son unas setenta líneas de
`socket` y `struct`.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

CHROME_NAMES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
)


class BrowserError(RuntimeError):
    """No se pudo renderizar la página con el navegador."""


def find_chrome(preferred: str = "") -> str:
    """Devuelve el ejecutable de Chrome/Chromium, o cadena vacía si no hay."""
    if preferred:
        if os.path.isfile(preferred) and os.access(preferred, os.X_OK):
            return preferred
        if found := shutil.which(preferred):
            return found
    for name in CHROME_NAMES:
        if found := shutil.which(name):
            return found
    return ""


# --------------------------------------------------------------- WebSocket
class _WebSocket:
    """Cliente WebSocket de cliente-a-servidor, lo justo para CDP (RFC 6455).

    No implementa extensiones ni fragmentación de salida: los mensajes que se
    mandan son órdenes JSON cortas. De entrada sí se juntan las continuaciones,
    porque el HTML de una página grande llega troceado.
    """

    def __init__(self, url: str, timeout: float = 60.0) -> None:
        parsed = urlparse(url)
        self._sock = socket.create_connection((parsed.hostname, parsed.port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._buf = b""

        key = base64.b64encode(secrets.token_bytes(16)).decode()
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        self._sock.sendall(
            (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {parsed.hostname}:{parsed.port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise BrowserError("Chrome cortó el saludo del WebSocket")
            head += chunk
        status, _, rest = head.partition(b"\r\n\r\n")
        if b" 101 " not in status.split(b"\r\n")[0]:
            raise BrowserError(f"Chrome rechazó la conexión CDP: {status.splitlines()[0]!r}")
        self._buf = rest

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise BrowserError("Chrome cerró la conexión CDP")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, text: str) -> None:
        payload = text.encode()
        n = len(payload)
        header = bytearray([0x81])               # FIN + opcode texto
        if n < 126:
            header.append(0x80 | n)              # el bit alto marca «enmascarado»
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = secrets.token_bytes(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + mask + masked)

    def recv(self) -> str:
        """Devuelve el siguiente mensaje de texto completo."""
        chunks: list[bytes] = []
        while True:
            first, second = self._read(2)
            fin, opcode = first & 0x80, first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            # El servidor nunca enmascara, así que no hay clave que leer.
            data = self._read(length) if length else b""

            if opcode == 0x9:                    # ping → pong con la misma carga
                mask = secrets.token_bytes(4)
                body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                n = len(body)
                if n < 126:
                    header = bytes([0x8A, 0x80 | n])
                elif n < 65536:
                    header = bytes([0x8A, 0x80 | 126]) + struct.pack(">H", n)
                else:
                    header = bytes([0x8A, 0x80 | 127]) + struct.pack(">Q", n)
                self._sock.sendall(header + mask + body)
                continue
            if opcode == 0xA:                    # pong suelto: se ignora
                continue
            if opcode == 0x8:
                raise BrowserError("Chrome cerró la conexión CDP")

            chunks.append(data)
            if fin:
                return b"".join(chunks).decode("utf-8", "replace")

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._sock.close()


# --------------------------------------------------------------------- CDP
# Copia el contenido de cada shadowRoot dentro de su anfitrión para que quede
# en el HTML serializado. Se procesan los más profundos primero: así, cuando le
# toca el turno a un shadowRoot exterior, los de dentro ya han dejado su copia
# en elementos vivos y esa copia viaja con el `innerHTML` del exterior. Al revés
# —de fuera hacia dentro— el contenido anidado se pierde.
_PIERCE_JS = r"""
(() => {
  const hosts = [];
  const collect = (root, depth) => {
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) { hosts.push([depth, el]); collect(el.shadowRoot, depth + 1); }
    }
  };
  collect(document, 0);
  hosts.sort((a, b) => b[0] - a[0]);
  for (const [, el] of hosts) {
    const holder = document.createElement('div');
    holder.setAttribute('data-shadow-root', '');
    try { holder.innerHTML = el.shadowRoot.innerHTML; } catch (e) { continue; }
    el.appendChild(holder);
  }
  return document.documentElement.outerHTML;
})()
"""

# Baja la página en saltos de una pantalla para despertar a los observadores de
# carga diferida, y vuelve arriba al terminar.
_SCROLL_JS = r"""
(() => {
  const step = window.innerHeight || 800;
  const total = Math.min(document.body ? document.body.scrollHeight : 0, step * 40);
  for (let y = 0; y <= total; y += step) window.scrollTo(0, y);
  window.scrollTo(0, 0);
  return total;
})()
"""

_TEXT_LEN_JS = "document.body ? document.body.innerText.length : 0"


class _Chrome:
    """Chrome sin cabeza arrancado en un perfil de usar y tirar."""

    def __init__(self, binary: str, timeout: float) -> None:
        self.profile = tempfile.mkdtemp(prefix="web2kindle-chrome.")
        self.ws: _WebSocket | None = None
        self.proc: subprocess.Popen | None = None
        self._id = 0
        try:
            self.proc = subprocess.Popen(
                [
                    binary,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "--disable-dev-shm-usage",
                    "--mute-audio",
                    "--hide-scrollbars",
                    "--window-size=1280,2200",
                    "--remote-debugging-port=0",   # que elija él y lo escriba en el perfil
                    "--remote-debugging-address=127.0.0.1",
                    f"--user-data-dir={self.profile}",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,        # grupo propio: poder matar a los hijos
            )
            self.port = self._wait_for_port(timeout=15.0)
            self.ws = _WebSocket(self._page_socket(), timeout=timeout)
        except BaseException:
            # Si el arranque falla a medias, Chrome no se queda huérfano ni
            # el perfil temporal en disco (antes esto solo lo limpiaba el
            # `finally` de render(), que nunca llegaba a ejecutarse).
            self.close()
            raise

    def _wait_for_port(self, timeout: float) -> int:
        marker = Path(self.profile) / "DevToolsActivePort"
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                raise BrowserError("Chrome terminó nada más arrancar")
            try:
                lines = marker.read_text(encoding="utf-8").split("\n")
                if len(lines) >= 2 and lines[0].strip().isdigit():
                    return int(lines[0].strip())
            except OSError:
                pass
            time.sleep(0.05)
        raise BrowserError("Chrome no publicó su puerto de depuración a tiempo")

    def _page_socket(self) -> str:
        url = f"http://127.0.0.1:{self.port}/json/list"
        with urllib.request.urlopen(url, timeout=10) as resp:
            targets = json.load(resp)
        for target in targets:
            if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                return target["webSocketDebuggerUrl"]
        raise BrowserError("Chrome no expuso ninguna pestaña por CDP")

    def cmd(self, method: str, **params: object) -> dict:
        if self.ws is None:
            raise BrowserError("Chrome ya está cerrado")
        self._id += 1
        want = self._id
        try:
            self.ws.send(json.dumps({"id": want, "method": method, "params": params}))
            while True:
                message = json.loads(self.ws.recv())
                if message.get("id") != want:
                    continue                      # evento asíncrono: no interesa
                if "error" in message:
                    raise BrowserError(
                        f"{method}: {message['error'].get('message', message['error'])}"
                    )
                return message.get("result", {})
        except (OSError, ValueError) as exc:      # timeout de socket, JSON roto…
            raise BrowserError(f"CDP falló en {method}: {exc}") from exc

    def evaluate(self, expression: str) -> object:
        result = self.cmd(
            "Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True
        )
        if details := result.get("exceptionDetails"):
            text = details.get("exception", {}).get("description") or details.get("text")
            raise BrowserError(f"JavaScript falló en la página: {text}")
        return result.get("result", {}).get("value")

    def close(self) -> None:
        if self.ws is not None:
            self.ws.close()
            self.ws = None
        if self.proc is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.proc.pid, 15)     # SIGTERM a todo el grupo
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(self.proc.pid, 9)  # SIGKILL si no respondió
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.proc.wait(timeout=5)
            self.proc = None
        shutil.rmtree(self.profile, ignore_errors=True)


def render(
    url: str,
    *,
    chrome_bin: str = "",
    budget: float = 25.0,
    user_agent: str = "",
) -> str:
    """Abre la URL en Chrome sin cabeza y devuelve el HTML ya montado.

    `budget` es el tope de segundos que se le concede a la página para terminar
    de cargar; se sale antes en cuanto el texto deja de crecer.
    """
    binary = find_chrome(chrome_bin)
    if not binary:
        raise BrowserError(
            "No hay Chrome ni Chromium instalado. Instala uno, o ajusta CHROME_BIN "
            "en la configuración."
        )

    chrome = _Chrome(binary, timeout=max(budget, 30.0) + 30.0)
    try:
        chrome.cmd("Page.enable")
        chrome.cmd("Runtime.enable")
        if user_agent:
            chrome.cmd("Network.setUserAgentOverride", userAgent=user_agent)
        chrome.cmd("Page.navigate", url=url)

        # Se sale en cuanto dos medidas seguidas dan el mismo texto: la página
        # ya no está montando nada. El presupuesto es solo el tope.
        deadline = time.time() + budget
        previous = -1
        while time.time() < deadline:
            time.sleep(1.0)
            current = int(chrome.evaluate(_TEXT_LEN_JS) or 0)
            if current > 400 and current == previous:
                break
            previous = current

        try:
            chrome.evaluate(_SCROLL_JS)
            time.sleep(1.2)
        except BrowserError:
            pass                                  # el scroll es una mejora, no un requisito

        html = chrome.evaluate(_PIERCE_JS)
        if not isinstance(html, str) or not html.strip():
            raise BrowserError("Chrome devolvió un documento vacío")
        return html
    finally:
        chrome.close()
