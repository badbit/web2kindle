"""Guardas anti-SSRF: destinos privados, esquemas y resolución."""

import socket

import pytest

from web2kindle import net


@pytest.fixture(autouse=True)
def _sin_cache():
    net._resolved_blocked.cache_clear()
    yield
    net._resolved_blocked.cache_clear()


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://192.168.1.1/",
        "http://[::1]/",
        "http://localhost:8000/",
        "http://printer.local/",
        "ftp://example.com/fichero",
        "file:///etc/passwd",
    ],
)
def test_destinos_no_publicos_se_bloquean(url):
    with pytest.raises(net.UnsafeURLError):
        net.validate_url(url)


def test_ip_publica_pasa_y_allow_private_desbloquea():
    assert net.validate_url("https://8.8.8.8/x") == "https://8.8.8.8/x"
    assert net.validate_url("http://127.0.0.1/", allow_private=True)


def test_host_que_resuelve_a_privado_se_bloquea(monkeypatch):
    def fake_getaddrinfo(host, port, proto=0, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]

    monkeypatch.setattr(net.socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(net.UnsafeURLError):
        net.validate_url("http://rebind.example/")
