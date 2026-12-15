"""Rutas de recursos (página ui/ e icono) en desarrollo y dentro del .exe de PyInstaller.

En el .exe "onefile", PyInstaller descomprime los datos en una carpeta temporal (`sys._MEIPASS`);
el script de compilación (tools/build_exe.py) copia `ui/` y el icono a `<_MEIPASS>/voicemod/`.
En desarrollo, `ui/` está junto a este módulo y el icono en `assets/` de la raíz del repo.
"""

from __future__ import annotations

import sys
from pathlib import Path

PACKAGE_NAME = "voicemod"
ICON_NAME = "voicemod.ico"
_PACKAGE_DIR = Path(__file__).resolve().parent


def is_frozen() -> bool:
    """True cuando corre dentro del .exe de PyInstaller."""
    return bool(getattr(sys, "frozen", False)) and hasattr(sys, "_MEIPASS")


def resource_root() -> Path:
    """Carpeta del paquete con los recursos (ui/, icono en el .exe)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS")) / PACKAGE_NAME
    return _PACKAGE_DIR


def resource_path(*parts: str) -> Path:
    """Ruta de un recurso relativo a la carpeta del paquete."""
    return resource_root().joinpath(*parts)


def ui_index() -> Path:
    """Página principal de la ventana."""
    return resource_path("ui", "index.html")


def app_icon_path() -> Path | None:
    """Icono .ico de la app, o None si no está (p. ej. paquete instalado sin el repo)."""
    if is_frozen():
        candidate = resource_path(ICON_NAME)
    else:
        candidate = _PACKAGE_DIR.parent.parent / "assets" / ICON_NAME
    return candidate if candidate.is_file() else None
