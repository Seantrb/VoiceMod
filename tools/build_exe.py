"""Compila dist/VoiceMod.exe con PyInstaller (Fase 4): un solo archivo, sin consola, con icono.

Uso (con el entorno virtual activo):
    pip install -r requirements-dev.txt
    python tools/build_exe.py

No hay .spec commiteado: los argumentos salen de `pyinstaller_args()` (función pura, con tests) y el
.spec que genera PyInstaller queda en build/ (ignorado por git, igual que dist/).
"""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXE_NAME = "VoiceMod"

logger = logging.getLogger("build_exe")

# Módulos que se cargan de forma dinámica (backends elegidos en tiempo de ejecución) y que el
# análisis estático de PyInstaller puede no ver.
HIDDEN_IMPORTS = (
    # pywebview: backend WinForms + Edge WebView2 vía pythonnet (clr) / clr_loader.
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
    "clr",
    "pythonnet",
    "clr_loader",
    # Bandeja y atajos globales: backends Win32.
    "pystray._win32",
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    # Mica (Windows 11): se importa dentro de funciones.
    "pywinstyles",
    # Extensión nativa de pedalboard (JUCE).
    "pedalboard_native",
)
# Paquetes con datos/binarios propios que hay que copiar enteros: DLL de PortAudio
# (_sounddevice_data), DLL de WebView2 y JS de pywebview (webview/lib, webview/js), pedalboard.
COLLECT_ALL = ("pedalboard", "webview", "_sounddevice_data")
# Nada de esto se usa y agranda el .exe.
EXCLUDES = ("tkinter", "pytest", "_pytest")


def build_path(current: str, windows_dir: str) -> str:
    """PATH para PyInstaller con System32 y Windows primero (sin duplicarlos).

    PyInstaller busca en el PATH las DLL del sistema que copia al .exe (MSVCP140.dll...). Si antes
    aparece otra carpeta con una copia vieja (p. ej. la del emulador de Android, 14.28), el .exe
    la usa y pedalboard (compilado con un runtime de C++ nuevo) se cae con acceso inválido.
    """
    first = [str(Path(windows_dir) / "System32"), str(Path(windows_dir))]
    seen = {p.casefold() for p in first}
    rest = [p for p in current.split(os.pathsep) if p and p.rstrip("\\/").casefold() not in seen]
    return os.pathsep.join(first + rest)


def format_size(size_bytes: int) -> str:
    """Tamaño legible en MB (1 MB = 1024 * 1024 bytes)."""
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def pyinstaller_args(root: Path = REPO_ROOT) -> list[str]:
    """Argumentos de línea de comandos de PyInstaller para compilar VoiceMod.exe desde `root`."""
    src = root / "src"
    icon = root / "assets" / "voicemod.ico"
    build = root / "build"
    args = [
        str(root / "tools" / "voicemod_entry.py"),
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", EXE_NAME,
        "--icon", str(icon),
        "--distpath", str(root / "dist"),
        "--workpath", str(build),
        "--specpath", str(build),
        "--paths", str(src),
        # Recursos que lee voicemod.resources desde <sys._MEIPASS>/voicemod/.
        "--add-data", f"{src / 'voicemod' / 'ui'}{os.pathsep}voicemod/ui",
        "--add-data", f"{icon}{os.pathsep}voicemod",
    ]
    for module in HIDDEN_IMPORTS:
        args += ["--hidden-import", module]
    for package in COLLECT_ALL:
        args += ["--collect-all", package]
    for module in EXCLUDES:
        args += ["--exclude-module", module]
    return args


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        import PyInstaller.__main__ as pyinstaller
    except ImportError:
        logger.error("Falta PyInstaller: instala las dependencias de desarrollo con "
                     "'pip install -r requirements-dev.txt'.")
        return 1
    icon = REPO_ROOT / "assets" / "voicemod.ico"
    if not icon.is_file():
        logger.error("Falta %s: genéralo con 'python tools/make_icon.py'.", icon)
        return 1
    os.environ["PATH"] = build_path(os.environ.get("PATH", ""), os.environ.get("SystemRoot", r"C:\Windows"))
    started = time.perf_counter()
    pyinstaller.run(pyinstaller_args(REPO_ROOT))
    exe = REPO_ROOT / "dist" / f"{EXE_NAME}.exe"
    if not exe.is_file():
        logger.error("PyInstaller terminó pero no se encontró %s", exe)
        return 1
    logger.info("Listo en %.0f s: %s (%s)", time.perf_counter() - started, exe, format_size(exe.stat().st_size))
    return 0


if __name__ == "__main__":
    sys.exit(main())
