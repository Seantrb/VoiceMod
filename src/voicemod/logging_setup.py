"""Logging de la ventana (y del .exe): archivo rotativo en %APPDATA%\\voicemod\\logs\\voicemod.log.

El .exe se compila sin consola: ahí `sys.stdout` y `sys.stderr` son None. Entonces sólo se escribe
al archivo, y los flujos None se cambian por un sumidero (os.devnull) para que `print()` o una
biblioteca que escriba en stderr no tumben la app. Las excepciones no controladas (hilo principal
y otros hilos) también van al log, con su traza. La consola (`--cli`) no usa este módulo.
"""

from __future__ import annotations

import faulthandler
import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path
from types import TracebackType
from typing import Any, TextIO

LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3
FILE_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
CONSOLE_FORMAT = "%(message)s"

logger = logging.getLogger("voicemod")
# Archivo abierto todo el proceso para faulthandler (fallos nativos: acceso inválido en una DLL).
_crash_file: TextIO | None = None


def log_file_path() -> Path:
    """%APPDATA%\\voicemod\\logs\\voicemod.log (o el home si no hay APPDATA), igual que config.json."""
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "voicemod" / "logs" / "voicemod.log"


def _usable_stream(stream: Any) -> bool:
    return stream is not None and callable(getattr(stream, "write", None))


def _ensure_std_streams() -> None:
    """Sin consola (.exe windowed) los flujos estándar son None: se reemplazan por os.devnull."""
    for name in ("stdout", "stderr"):
        if not _usable_stream(getattr(sys, name, None)):
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115 - vive todo el proceso


def setup_gui_logging(level: int = logging.INFO) -> Path | None:
    """Configura el log de archivo (+ consola si existe). Devuelve la ruta del log o None si no se pudo."""
    console: TextIO | None = sys.stdout if _usable_stream(sys.stdout) else None
    _ensure_std_streams()
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)

    if console is not None:
        # Nombres de dispositivos con caracteres raros no deben romper la consola cp1252.
        reconfigure = getattr(console, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass
        stream_handler = logging.StreamHandler(console)
        stream_handler.setFormatter(logging.Formatter(CONSOLE_FORMAT))
        root.addHandler(stream_handler)

    path = log_file_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
        )
    except OSError as exc:
        # Sin archivo la app sigue (con consola, si la hay).
        logger.warning("No se pudo abrir el archivo de log %s: %s", path, exc)
        install_exception_hooks()
        return None
    file_handler.setFormatter(logging.Formatter(FILE_FORMAT))
    root.addHandler(file_handler)
    install_exception_hooks()
    _enable_crash_dump(path.with_name("voicemod-crash.log"))
    return path


def _enable_crash_dump(path: Path) -> None:
    """Un fallo nativo (p. ej. 0xC0000005) no pasa por excepthook: faulthandler deja la pila de Python.

    Va a un archivo aparte (no al log rotativo: al rotar se cerraría el descriptor que usa).
    """
    global _crash_file
    try:
        crash_file = open(path, "a", encoding="utf-8")  # noqa: SIM115 - vive todo el proceso
        faulthandler.enable(file=crash_file, all_threads=True)
    except (OSError, ValueError, RuntimeError) as exc:
        logger.warning("No se pudo activar el volcado de fallos nativos: %s", exc)
        return
    previous, _crash_file = _crash_file, crash_file
    if previous is not None:
        previous.close()


def install_exception_hooks() -> None:
    """Manda al log las excepciones no controladas del hilo principal y de los demás hilos."""

    def excepthook(exc_type: type[BaseException], exc: BaseException,
                   tb: TracebackType | None) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logger.critical("Excepción no controlada", exc_info=(exc_type, exc, tb))

    def thread_excepthook(args: threading.ExceptHookArgs) -> None:
        if issubclass(args.exc_type, SystemExit):
            return
        name = args.thread.name if args.thread is not None else "?"
        logger.critical("Excepción no controlada en el hilo %s", name,
                        exc_info=(args.exc_type, args.exc_value or args.exc_type(), args.exc_traceback))

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook
