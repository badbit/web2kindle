#!/usr/bin/env bash
# Instalador de web2kindle. Sin sudo: todo va a ~/.local.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
bin_dir="$HOME/.local/bin"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

# --- Lo imprescindible ------------------------------------------------------
command -v python3 >/dev/null || die 'Falta python3.'
python3 - <<'PY' || die 'web2kindle necesita Python 3.10 o posterior.'
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY
info "Python $(python3 -c 'import platform; print(platform.python_version())')"

# --- Lo opcional, que conviene saber si falta ------------------------------
chrome=$(command -v google-chrome || command -v google-chrome-stable \
      || command -v chromium || command -v chromium-browser || true)
if [[ -z $chrome ]]; then
    warn 'Sin Chrome ni Chromium: las páginas que montan el texto con JavaScript'
    warn 'no se podrán leer. Instala uno de los dos o ajusta CHROME_BIN.'
else
    info "Navegador para el renderizado: $chrome"
fi

command -v ebook-convert >/dev/null \
    || warn 'Sin `ebook-convert` (calibre): el modo --local, que hace AZW3 para USB, no estará.'

# --- Instalación ------------------------------------------------------------
# pipx es lo correcto: aísla las dependencias y deja los comandos en el PATH.
# Si no está, pip --user sirve igual, solo que compartiendo el entorno.
if command -v pipx >/dev/null; then
    info 'Instalando con pipx'
    pipx install --force "$here"
elif command -v uv >/dev/null; then
    info 'Instalando con uv tool'
    uv tool install --force "$here"
else
    warn 'Ni pipx ni uv están instalados; se usa pip --user (puede fallar en'
    warn 'entornos "externally managed"; en ese caso: sudo apt install pipx).'
    info 'Instalando con pip --user'
    python3 -m pip install --user --upgrade "$here" \
        || die 'pip falló. Instala pipx (sudo apt install pipx) y repite.'
fi

hash -r
if command -v web2kindle >/dev/null; then
    w2k=web2kindle
elif [[ -x "$bin_dir/web2kindle" ]]; then
    w2k="$bin_dir/web2kindle"
    warn "$bin_dir no está en tu PATH; añádelo a ~/.bashrc y vuelve a abrir la terminal."
else
    die 'La instalación terminó pero no aparece el comando `web2kindle`.'
fi

# --- Configuración ----------------------------------------------------------
# La crea el propio programa: así el instalador no duplica la plantilla ni la
# generación del token.
info 'Preparando la configuración'
"$w2k" --init-config

cat <<'FIN'

Antes del primer envío, dos pasos manuales en Amazon:

  1. Gestionar contenido y dispositivos → Preferencias → Configuración de
     documentos personales → añade tu dirección remitente a la lista de
     correos aprobados. Sin esto Amazon descarta el correo SIN avisar.
  2. Copia de esa misma pantalla la dirección @kindle.com del dispositivo
     y ponla en KINDLE_ADDR.

Después:
  web2kindle --check
  web2kindle --no-send https://es.wikipedia.org/wiki/Tinta_electrónica
FIN
