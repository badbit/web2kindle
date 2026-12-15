"""Configuración: se sigue leyendo el mismo `CLAVE=valor` de siempre.

El fichero nació para que lo cargara `source` desde un script de shell. Aquí ya
no se ejecuta nada —se parsea con `shlex`, que quita las comillas igual que lo
haría el shell— pero se conserva el formato y la ruta para que una instalación
previa siga funcionando sin tocar nada.
"""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

APP = "web2kindle"


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP


def config_path() -> Path:
    return config_dir() / "config"


def state_dir() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / APP


def log_path() -> Path:
    return state_dir() / "log"


class ConfigError(RuntimeError):
    """Falta algo en la configuración, con un mensaje que dice qué."""


# Valores de la plantilla: si alguno sobrevive, el fallo real llega mucho más
# tarde y disfrazado (un error de DNS, un correo que Amazon tira en silencio).
PLACEHOLDERS = {
    "tu_usuario@disroot.org",
    "tu_contraseña",
    "tu_kindle@kindle.com",
    "cambia_esto",
    "",
}


@dataclass(slots=True)
class Config:
    # --- SMTP ---------------------------------------------------------------
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_enc: str = "SSL"          # SSL (implícito, 465) | TLS (STARTTLS, 587) | NONE
    smtp_user: str = ""
    smtp_pass: str = ""
    from_addr: str = ""
    kindle_addr: str = ""

    # --- salida -------------------------------------------------------------
    local_dir: Path = field(default_factory=lambda: Path.home() / "Offline/kindle/salida")
    output_profile: str = "kindle_pw3"

    # --- servidor local -----------------------------------------------------
    server_port: int = 8231
    server_token: str = ""

    # --- extracción ---------------------------------------------------------
    chrome_bin: str = ""
    min_chars: int = 1500
    abort_chars: int = 200
    timeout: float = 30.0
    browser_budget: float = 25.0
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )

    # --- libro --------------------------------------------------------------
    language: str = ""             # vacío = el que declare la página
    embed_images: bool = True
    image_max_width: int = 1200
    image_grayscale: bool = False
    make_cover: bool = True
    justify: bool = False          # ver assets/kindle.css: apagado a propósito
    css_file: str = ""             # hoja propia que sustituye a la de serie
    allow_private_urls: bool = False  # True = también se descarga de la LAN/localhost

    # ------------------------------------------------------------------ carga
    @classmethod
    def load(cls, path: Path | str | None = None, *, required: bool = False) -> Config:
        path = Path(path) if path else config_path()
        if not path.exists():
            if required:
                raise ConfigError(
                    f"No existe {path}.\n"
                    f"   Créalo con: web2kindle --init-config"
                )
            return cls()
        return cls.from_mapping(parse_env_file(path))

    @classmethod
    def from_mapping(cls, raw: dict[str, str]) -> Config:
        get = raw.get
        cfg = cls()
        cfg.smtp_host = get("SMTP_HOST", cfg.smtp_host)
        cfg.smtp_port = _int(get("SMTP_PORT"), cfg.smtp_port)
        cfg.smtp_enc = _smtp_enc(get("SMTP_ENC") or cfg.smtp_enc)
        cfg.smtp_user = get("SMTP_USER", cfg.smtp_user)
        cfg.smtp_pass = get("SMTP_PASS", cfg.smtp_pass)
        cfg.from_addr = get("FROM_ADDR", cfg.from_addr)
        cfg.kindle_addr = get("KINDLE_ADDR", cfg.kindle_addr)

        if local := get("LOCAL_DIR"):
            cfg.local_dir = Path(os.path.expanduser(os.path.expandvars(local)))
        cfg.output_profile = get("OUTPUT_PROFILE") or cfg.output_profile

        cfg.server_port = _int(get("SERVER_PORT"), cfg.server_port)
        cfg.server_token = get("SERVER_TOKEN", cfg.server_token)

        cfg.chrome_bin = get("CHROME_BIN", cfg.chrome_bin)
        cfg.min_chars = _int(get("MIN_CHARS"), cfg.min_chars)
        cfg.abort_chars = _int(get("ABORT_CHARS"), cfg.abort_chars)
        cfg.timeout = _float(get("TIMEOUT"), cfg.timeout)
        cfg.browser_budget = _float(get("BROWSER_BUDGET"), cfg.browser_budget)
        # Vacío no vale: hay servidores que rechazan las peticiones sin User-Agent.
        cfg.user_agent = get("USER_AGENT") or cfg.user_agent

        cfg.language = get("LANGUAGE", cfg.language)
        cfg.embed_images = _bool(get("EMBED_IMAGES"), cfg.embed_images)
        cfg.image_max_width = _int(get("IMAGE_MAX_WIDTH"), cfg.image_max_width)
        cfg.image_grayscale = _bool(get("IMAGE_GRAYSCALE"), cfg.image_grayscale)
        cfg.make_cover = _bool(get("COVER"), cfg.make_cover)
        cfg.justify = _bool(get("JUSTIFY"), cfg.justify)
        cfg.css_file = get("CSS_FILE", cfg.css_file)
        cfg.allow_private_urls = _bool(get("ALLOW_PRIVATE_URLS"), cfg.allow_private_urls)
        return cfg

    # ------------------------------------------------------------ validación
    def require_send(self) -> None:
        """Comprueba lo imprescindible para enviar, antes de convertir nada."""
        faltan = [
            nombre
            for nombre, valor in (
                ("SMTP_HOST", self.smtp_host),
                ("SMTP_USER", self.smtp_user),
                ("SMTP_PASS", self.smtp_pass),
                ("FROM_ADDR", self.from_addr),
                ("KINDLE_ADDR", self.kindle_addr),
            )
            if valor in PLACEHOLDERS
        ]
        if faltan:
            raise ConfigError(
                "Sin terminar de configurar: " + ", ".join(faltan) + f"\n   Edita {config_path()}"
            )

    @property
    def kindle_warning(self) -> str:
        """Aviso no fatal cuando el destino no parece una dirección de Kindle."""
        if self.kindle_addr and not self.kindle_addr.endswith("@kindle.com"):
            return (
                f"KINDLE_ADDR ({self.kindle_addr}) no acaba en @kindle.com; "
                "¿seguro que es la dirección del dispositivo?"
            )
        return ""


# Solo a las rutas se les expande `$HOME` y similares. Expandir una contraseña
# (`SMTP_PASS=pa$HOMEss`) corrumpía el secreto en silencio.
_EXPAND_KEYS = frozenset({"LOCAL_DIR", "CSS_FILE", "CHROME_BIN"})


def parse_env_file(path: Path) -> dict[str, str]:
    """Lee un fichero `CLAVE=valor` sin ejecutarlo.

    Sin comillas el valor es **todo** lo que sigue al `=` (sin espacios se
    pierde en silencio una contraseña con espacios, y un `#` pegado a la
    palabra tampoco es comentario). Con comillas, `shlex` quita las comillas
    como lo haría el shell. `$VARIABLE` solo se expande en claves de ruta.
    Lo que no encaje se ignora: puede llevar comentarios y líneas sueltas.
    """
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        key = key.strip()
        raw = raw.strip()
        if raw[:1] in ("'", '"'):
            try:
                parts = shlex.split(raw, comments=True)
                value = parts[0] if parts else ""
            except ValueError:                   # comillas sin cerrar
                value = raw.strip("'\"")
        else:
            # Comentario solo si va precedido de espacio (`clave # nota`).
            value = raw
            for sep in (" #", "\t#"):
                if sep in value:
                    value = value.split(sep, 1)[0]
            value = value.strip()
        if key in _EXPAND_KEYS:
            value = os.path.expandvars(os.path.expanduser(value))
        out[key] = value
    return out


def _smtp_enc(value: str) -> str:
    """Normaliza SMTP_ENC y rechaza valores que caerían a texto plano."""
    enc = (value or "SSL").strip().upper()
    if enc == "STARTTLS":
        enc = "TLS"
    if enc not in {"SSL", "TLS", "NONE"}:
        raise ConfigError(
            f"SMTP_ENC={value!r} no vale: usa SSL (465), TLS (587) o NONE"
        )
    return enc


def _int(value: str | None, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _float(value: str | None, default: float) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "si", "sí", "yes", "true", "on"}
