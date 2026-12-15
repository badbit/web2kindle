"""El envío, con un SMTP de mentira: aquí no sale ningún correo de verdad."""

import smtplib

import pytest

from web2kindle import send
from web2kindle.config import Config, ConfigError


def configurada(**cambios) -> Config:
    base = dict(
        smtp_host="smtp.disroot.org",
        smtp_port=465,
        smtp_enc="SSL",
        smtp_user="yo@disroot.org",
        smtp_pass="secreto",
        from_addr="yo@disroot.org",
        kindle_addr="yo@kindle.com",
    )
    base.update(cambios)
    return Config(**base)


class SMTPFalso:
    """Anota lo que se le pide, sin abrir ningún socket."""

    instancias: list["SMTPFalso"] = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.context = host, port, context
        self.acciones: list[str] = []
        self.mensaje = None
        SMTPFalso.instancias.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def ehlo(self):
        self.acciones.append("ehlo")

    def starttls(self, context=None):
        self.acciones.append("starttls")

    def login(self, user, password):
        self.acciones.append(f"login:{user}")

    def send_message(self, mensaje):
        self.acciones.append("send")
        self.mensaje = mensaje


@pytest.fixture
def smtp(monkeypatch):
    SMTPFalso.instancias.clear()
    monkeypatch.setattr(smtplib, "SMTP_SSL", SMTPFalso)
    monkeypatch.setattr(smtplib, "SMTP", SMTPFalso)
    return SMTPFalso


def test_el_correo_lleva_el_epub_adjunto(smtp):
    send.send(b"PK\x03\x04datos", "articulo.epub", subject="Un artículo", cfg=configurada())
    mensaje = smtp.instancias[0].mensaje
    adjuntos = list(mensaje.iter_attachments())
    assert len(adjuntos) == 1
    assert adjuntos[0].get_filename() == "articulo.epub"
    assert adjuntos[0].get_content_type() == "application/epub+zip"
    assert adjuntos[0].get_payload(decode=True) == b"PK\x03\x04datos"


def test_las_cabeceras_salen_de_la_configuracion(smtp):
    send.send(b"x", "a.epub", subject="Título", cfg=configurada())
    mensaje = smtp.instancias[0].mensaje
    assert mensaje["From"] == "yo@disroot.org"
    assert mensaje["To"] == "yo@kindle.com"
    assert mensaje["Subject"] == "Título"


def test_ssl_directo_no_hace_starttls(smtp):
    send.send(b"x", "a.epub", subject="t", cfg=configurada(smtp_enc="SSL"))
    assert "starttls" not in smtp.instancias[0].acciones
    assert smtp.instancias[0].port == 465


def test_starttls_cuando_toca(smtp):
    send.send(b"x", "a.epub", subject="t", cfg=configurada(smtp_enc="TLS", smtp_port=587))
    assert "starttls" in smtp.instancias[0].acciones


def test_con_usuario_se_autentica(smtp):
    send.send(b"x", "a.epub", subject="t", cfg=configurada())
    assert "login:yo@disroot.org" in smtp.instancias[0].acciones


def test_sin_usuario_no_se_manda_ningun_login(smtp):
    """Un relé local no pide credenciales; mandarlas sería un fallo.

    Se prueba sobre `_deliver` porque `send` exige antes SMTP_USER: por la
    puerta principal no se llega nunca a este caso.
    """
    from email.message import EmailMessage

    send._deliver(EmailMessage(), configurada(smtp_user="", smtp_enc="NONE", smtp_port=25))
    assert not any(a.startswith("login") for a in smtp.instancias[0].acciones)


def test_sin_configurar_ni_se_intenta(smtp):
    with pytest.raises(ConfigError):
        send.send(b"x", "a.epub", subject="t", cfg=configurada(smtp_pass="tu_contraseña"))
    assert smtp.instancias == []


def test_un_epub_enorme_se_rechaza_antes_de_conectar(smtp):
    enorme = b"0" * (send.MAX_MESSAGE_BYTES // 2 * 3)
    with pytest.raises(send.SendError, match="no cabe"):
        send.send(enorme, "a.epub", subject="t", cfg=configurada())
    assert smtp.instancias == []


def test_starttls_vale_como_alias(smtp):
    send.send(b"x", "a.epub", subject="t",
              cfg=configurada(smtp_enc="STARTTLS", smtp_port=587))
    assert "starttls" in smtp.instancias[0].acciones


def test_smtp_enc_desconocido_no_manda_en_claro(smtp):
    with pytest.raises(send.SendError):
        send.send(b"x", "a.epub", subject="t", cfg=configurada(smtp_enc="BOGUS"))
    assert smtp.instancias == []


@pytest.mark.parametrize(
    ("excepcion", "texto"),
    [
        (smtplib.SMTPAuthenticationError(535, b"nope"), "contraseña de aplicación"),
        (smtplib.SMTPSenderRefused(550, b"no", "yo@disroot.org"), "remitente"),
        (smtplib.SMTPRecipientsRefused({"yo@kindle.com": (550, b"no")}), "@kindle.com"),
        (smtplib.SMTPNotSupportedError("sin STARTTLS"), "SMTP_ENC"),
        (OSError("conexión rechazada"), "Revisa host, puerto"),
    ],
)
def test_los_fallos_se_traducen_a_algo_accionable(monkeypatch, excepcion, texto):
    def explota(*_args, **_kwargs):
        raise excepcion

    monkeypatch.setattr(smtplib, "SMTP_SSL", explota)
    with pytest.raises(send.SendError, match=texto):
        send.send(b"x", "a.epub", subject="t", cfg=configurada())
