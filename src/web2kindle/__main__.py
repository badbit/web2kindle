"""Permite `python -m web2kindle` además del script instalado."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
