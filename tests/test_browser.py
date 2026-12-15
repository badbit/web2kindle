"""Regresiones del renderizado: el puerto de CDP y el WebSocket a mano."""

import struct

from web2kindle import browser


class _ProcFalso:
    pid = 999999

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


def test_wait_for_port_lee_el_fichero_de_chrome(tmp_path):
    """`marker` era un str: `.read_text` lanzaba AttributeError y toda la vía
    JavaScript moría (sin tests, pasó inadvertido)."""
    perfil = tmp_path / "perfil"
    perfil.mkdir()
    (perfil / "DevToolsActivePort").write_text("54321\n/ws/devtools/page/1\n")
    chrome = browser._Chrome.__new__(browser._Chrome)
    chrome.profile = str(perfil)
    chrome.proc = _ProcFalso()
    assert chrome._wait_for_port(timeout=2) == 54321


def test_close_sin_ws_ni_proceso_limpia_el_perfil(tmp_path):
    perfil = tmp_path / "perfil"
    perfil.mkdir()
    chrome = browser._Chrome.__new__(browser._Chrome)
    chrome.profile = str(perfil)
    chrome.ws = None
    chrome.proc = None
    chrome.close()                      # no debe lanzar
    assert not perfil.exists()


def _frame(opcode: int, payload: bytes, fin: bool = True) -> bytes:
    first = (0x80 if fin else 0) | opcode
    n = len(payload)
    if n < 126:
        header = bytes([first, n])
    elif n < 65536:
        header = bytes([first, 126]) + struct.pack(">H", n)
    else:
        header = bytes([first, 127]) + struct.pack(">Q", n)
    return header + payload


class _SockFalso:
    def __init__(self):
        self.enviado = b""

    def sendall(self, data):
        self.enviado += data

    def recv(self, n):                   # no debería hacer falta: todo está en _buf
        raise AssertionError("recv inesperado")


def test_pong_con_carga_larga_usa_longitud_de_dos_bytes():
    ws = browser._WebSocket.__new__(browser._WebSocket)
    ws._sock = _SockFalso()
    ws._buf = _frame(0x9, b"x" * 200) + _frame(0x1, b"ok")
    assert ws.recv() == "ok"
    # opcode pong, máscara puesta, longitud marcada como 126…
    assert ws._sock.enviado[0] == 0x8A
    assert ws._sock.enviado[1] == 0x80 | 126
    assert struct.unpack(">H", ws._sock.enviado[2:4])[0] == 200


def test_arranque_fallido_no_deja_chrome_huerfano(tmp_path, monkeypatch):
    """Si Chrome muere al arrancar, el perfil temporal se borra igualmente."""
    class ProcesoMalo(_ProcFalso):
        def poll(self):
            return 1

    perfil = tmp_path / "perfil-chrome"
    perfil.mkdir()
    monkeypatch.setattr(browser.tempfile, "mkdtemp", lambda **k: str(perfil))
    monkeypatch.setattr(browser.subprocess, "Popen", lambda *a, **k: ProcesoMalo())
    try:
        browser._Chrome("chrome", timeout=5)
    except browser.BrowserError:
        pass
    else:
        raise AssertionError("debió fallar el arranque")
    assert not perfil.exists()
