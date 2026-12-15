"""Genera assets/voicemod.ico (16..256 px) con el mismo dibujo que el icono de la bandeja.

Uso:  python tools/make_icon.py
El .ico resultante se commitea (lo usan la ventana y el .exe); regenerarlo sólo si cambia el dibujo
de `voicemod.tray.make_icon_image`.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from voicemod.tray import make_icon_image  # noqa: E402 - tras ajustar sys.path

logger = logging.getLogger("make_icon")

ICON_PATH = REPO_ROOT / "assets" / "voicemod.ico"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def write_icon(target: Path = ICON_PATH) -> Path:
    """Dibuja el icono a 256 px y lo guarda como .ico con todos los tamaños de ICON_SIZES."""
    target.parent.mkdir(parents=True, exist_ok=True)
    image = make_icon_image(max(ICON_SIZES))
    image.save(target, format="ICO", sizes=[(s, s) for s in ICON_SIZES])
    return target


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    path = write_icon()
    logger.info("Icono generado: %s (%d bytes)", path, path.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
