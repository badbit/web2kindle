"""Guardas de red para las descargas: tamaño, destinos y redirecciones.

`urllib` sigue redirecciones solo sin mirar a dónde van, así que una página
pública puede acabar apuntando a 169.254.169.254 o a un servicio de la LAN.
Aquí cada salto (y la URL inicial) se comprueba: esquema http/https y ningún
host privado/reservado, salvo que el usuario active `ALLOW_PRIVATE_URLS`
(por ejemplo para leer su propia documentación local).

Ojo: esto reduce el riesgo, no lo elimina — entre resolver y conectar hay una
ventana TOCTOU/DNS-rebinding que una herramienta de este tamaño no cierra.
``validate_url`` se cachea por host/puerto para no resolver en cada imagen.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.request
from functools import lru_cache
from urllib.parse import urlsplit


class UnsafeURLError(ValueError):
    """La URL apunta a un destino no público o no es http/https."""


_BLOCKED_SUFFIXES = (".local", ".internal", ".lan", ".home", ".corp")


def _ip_blocked(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return not addr.is_global


@lru_cache(maxsize=512)
def _resolved_blocked(host: str, port: int) -> bool:
    """True si el host resuelve a alguna dirección no global."""
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return False                     # que urllib dé el error de verdad
    return any(_ip_blocked(info[4][0]) for info in infos)


def validate_url(url: str, *, allow_private: bool = False) -> str:
    """Devuelve la URL si es descargable, o lanza `UnsafeURLError`."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURLError(f"esquema no permitido en {url!r}")
    host = (parts.hostname or "").lower()
    if not host:
        raise UnsafeURLError(f"sin host en {url!r}")
    if allow_private:
        return url
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeURLError(f"host local bloqueado: {host}")
    try:
        literal_blocked = _ip_blocked(host)
        is_ip = ipaddress.ip_address(host)
    except ValueError:
        is_ip = None
        puerto = parts.port or (443 if parts.scheme == "https" else 80)
        literal_blocked = _resolved_blocked(host, puerto)
    if is_ip is not None and literal_blocked:
        raise UnsafeURLError(f"dirección IP no pública: {host}")
    if is_ip is None and literal_blocked:
        raise UnsafeURLError(f"{host} resuelve a una dirección no pública")
    return url


class _GuardedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private: bool) -> None:
        super().__init__()
        self._allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl, allow_private=self._allow_private)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(request, *, timeout: float = 30.0, allow_private: bool = False):
    """Abre `request` validando el destino inicial y cada redirección."""
    url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
    validate_url(url, allow_private=allow_private)
    opener = urllib.request.build_opener(_GuardedRedirectHandler(allow_private))
    return opener.open(request, timeout=timeout)
