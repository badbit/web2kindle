"""Servidor local: token, Host, salud sin fuga y cola acotada."""

import http.client
import json
import threading

import pytest

from web2kindle import server
from web2kindle.config import Config

TOKEN = "tok-secreto"


def _reset():
    with server.ESTADO.lock:
        server.ESTADO.pendientes = 0
        server.ESTADO.ok = server.ESTADO.error = 0
        server.ESTADO.ultimo = None
        server.ESTADO.trabajos.clear()


@pytest.fixture()
def servidor(monkeypatch):
    _reset()
    llamadas = []

    def trabajo_falso(url, modo, cfg, job_id=""):
        llamadas.append((url, modo, job_id))
        if job_id:
            server.ESTADO.registrar(job_id, url=url, modo=modo, estado="en curso")

    monkeypatch.setattr(server, "run_job", trabajo_falso)
    handler = server.Handler
    handler.cfg = Config(server_token=TOKEN)
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    puerto = httpd.server_address[1]
    hilo = threading.Thread(target=httpd.serve_forever, daemon=True)
    hilo.start()
    yield puerto, llamadas
    httpd.shutdown()
    httpd.server_close()
    _reset()


def _peticion(puerto, method, path, body=None, headers=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", puerto, timeout=10)
    hdrs = dict(headers or {})
    if host is not None:
        hdrs["Host"] = host
    conn.request(method, path, body=body, headers=hdrs)
    resp = conn.getresponse()
    datos = resp.read()
    conn.close()
    try:
        return resp.status, json.loads(datos or b"{}")
    except json.JSONDecodeError:
        return resp.status, {}


def test_health_sin_token_no_filtra_el_ultimo_trabajo(servidor):
    puerto, _ = servidor
    server.ESTADO.ultimo = {"url": "https://e.org/secreto", "detalle": "Título"}
    estado, cuerpo = _peticion(puerto, "GET", "/health")
    assert estado == 200
    assert "ultimo" not in cuerpo
    assert "secreto" not in json.dumps(cuerpo)


def test_health_con_token_si_muestra_el_detalle(servidor):
    puerto, _ = servidor
    estado, cuerpo = _peticion(
        puerto, "GET", "/health", headers={"X-Web2kindle-Token": TOKEN}
    )
    assert estado == 200 and "ultimo" in cuerpo


def test_host_ajeno_se_rechaza(servidor):
    puerto, _ = servidor
    estado, _ = _peticion(puerto, "GET", "/health", host="evil.example")
    assert estado == 403


def test_send_y_status(servidor):
    puerto, llamadas = servidor
    estado, cuerpo = _peticion(
        puerto, "POST", "/send",
        body=json.dumps({"url": "https://e.org/a", "token": TOKEN}),
        headers={"Content-Type": "application/json"},
    )
    assert estado == 202 and cuerpo["id"]
    assert llamadas, "el trabajo debería haberse lanzado"
    estado, cuerpo = _peticion(
        puerto, "GET", f"/status?id={llamadas[0][2]}&token={TOKEN}"
    )
    assert estado == 200 and cuerpo["estado"] == "en curso"
    estado, _ = _peticion(puerto, "GET", "/status?id=x&token=mal")
    assert estado == 401


def test_send_sin_token_no_lanza_nada(servidor):
    puerto, llamadas = servidor
    estado, _ = _peticion(
        puerto, "POST", "/send",
        body=json.dumps({"url": "https://e.org/a", "token": "no"}),
        headers={"Content-Type": "application/json"},
    )
    assert estado == 401 and not llamadas


def test_cola_llena_devuelve_429(servidor):
    puerto, _ = servidor
    with server.ESTADO.lock:
        server.ESTADO.pendientes = server.MAX_PENDIENTES
    estado, _ = _peticion(
        puerto, "POST", "/send",
        body=json.dumps({"url": "https://e.org/a", "token": TOKEN}),
        headers={"Content-Type": "application/json"},
    )
    assert estado == 429
