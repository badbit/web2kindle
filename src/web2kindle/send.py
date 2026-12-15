"""Envío del EPUB al Kindle por correo (Send to Kindle), con `smtplib`.

**Se manda EPUB, nunca MOBI.** Amazon retiró el MOBI de Send-to-Kindle en 2022;
hoy acepta EPUB, PDF, DOCX, TXT, RTF y HTML, y convierte el EPUB a su formato
interno ya en el dispositivo. Generar un MOBI solo consigue que el correo
rebote.

Los dos motivos por los que esto falla casi siempre están del lado de Amazon y
no se pueden comprobar desde aquí:

1. `FROM_ADDR` tiene que estar dada de alta en la lista de remitentes aprobados
   de la cuenta. Si no lo está, Amazon **descarta el correo en silencio**: no
   hay rebote, no hay aviso, y el documento no aparece nunca.
2. Con verificación en dos pasos en el SMTP (Gmail, Outlook), la contraseña no
   es la de la cuenta sino una **contraseña de aplicación**.

Frente a `calibre-smtp`, que es lo que se usaba antes, esto además deja de
pasar la contraseña por `argv`, donde cualquier proceso del equipo podía verla
con `ps` mientras durase el envío.
"""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage

from .config import Config
from .config import _smtp_enc as _normalize_enc

# Amazon lo ha ido moviendo; hoy documenta 50 MB por mensaje, contando ya la
# codificación del adjunto.
MAX_MESSAGE_BYTES = 50 * 1024 * 1024

# base64 engorda el adjunto un 37 %; se deja margen para eso y las cabeceras.
_BASE64_OVERHEAD = 1.40


class SendError(RuntimeError):
    """Fallo de envío, con un mensaje que dice qué hay que arreglar."""


def send(data: bytes, filename: str, *, subject: str, cfg: Config) -> None:
    """Manda el EPUB como adjunto a la dirección @kindle.com configurada."""
    cfg.require_send()

    if int(len(data) * _BASE64_OVERHEAD) > MAX_MESSAGE_BYTES:
        raise SendError(
            f"«{filename}» ocupa {len(data) / 1024 / 1024:.1f} MB y no cabe en un correo "
            f"(el tope de Amazon son {MAX_MESSAGE_BYTES // 1024 // 1024} MB). "
            "Prueba con EMBED_IMAGES=0 o baja IMAGE_MAX_WIDTH."
        )

    mensaje = EmailMessage()
    mensaje["From"] = cfg.from_addr
    mensaje["To"] = cfg.kindle_addr
    # Amazon usa el asunto como título cuando el documento no trae metadatos.
    # Los nuestros sí los traen, pero así el correo se identifica en la bandeja.
    mensaje["Subject"] = subject
    mensaje.set_content(
        f"{subject}\n\nEnviado con web2kindle. El adjunto es un EPUB; Send to Kindle "
        "lo convierte al recibirlo.\n"
    )
    mensaje.add_attachment(
        data, maintype="application", subtype="epub+zip", filename=filename
    )

    _deliver(mensaje, cfg)


def _deliver(mensaje: EmailMessage, cfg: Config) -> None:
    contexto = ssl.create_default_context()
    try:
        encriptado = _normalize_enc(cfg.smtp_enc or "SSL")
    except Exception as exc:             # ConfigError: no se manda en claro jamás
        raise SendError(str(exc)) from exc

    try:
        if encriptado == "SSL":
            # SMTPS: TLS desde el saludo, el caso del puerto 465.
            servidor = smtplib.SMTP_SSL(
                cfg.smtp_host, cfg.smtp_port, timeout=120, context=contexto
            )
        else:
            servidor = smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=120)
        with servidor:
            servidor.ehlo()
            if encriptado == "TLS":
                servidor.starttls(context=contexto)
                servidor.ehlo()
            if cfg.smtp_user:
                servidor.login(cfg.smtp_user, cfg.smtp_pass)
            servidor.send_message(mensaje)

    except smtplib.SMTPAuthenticationError as exc:
        raise SendError(
            f"El servidor rechazó las credenciales de «{cfg.smtp_user}» ({exc.smtp_code}). "
            "Con verificación en dos pasos hace falta una contraseña de aplicación, "
            "no la de la cuenta."
        ) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise SendError(
            f"El servidor no aceptó «{cfg.kindle_addr}» ({exc.recipients}). "
            "Comprueba que la dirección acaba en @kindle.com."
        ) from exc
    except smtplib.SMTPSenderRefused as exc:
        raise SendError(
            f"El servidor rechazó el remitente «{cfg.from_addr}» ({exc.smtp_code}). "
            "Suele ser que no coincide con la cuenta autenticada del SMTP."
        ) from exc
    except smtplib.SMTPNotSupportedError as exc:
        raise SendError(
            f"{cfg.smtp_host}:{cfg.smtp_port} no admite lo que se le pidió ({exc}). "
            "Revisa SMTP_ENC: SSL para el puerto 465, TLS para el 587."
        ) from exc
    except (smtplib.SMTPException, ssl.SSLError, OSError) as exc:
        raise SendError(
            f"No se pudo entregar el correo a {cfg.smtp_host}:{cfg.smtp_port} ({exc}). "
            "Revisa host, puerto y si toca SSL directo (465) o STARTTLS (587)."
        ) from exc
