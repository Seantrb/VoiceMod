"""Tests de logging_setup.py: log rotativo en %APPDATA%, .exe sin consola y excepciones no controladas."""

from __future__ import annotations

import io
import logging
import logging.handlers
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from voicemod import logging_setup


@pytest.fixture(autouse=True)
def _restore_logging_and_hooks() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    hooks = (sys.excepthook, threading.excepthook)
    streams = (sys.stdout, sys.stderr)
    yield
    for handler in list(root.handlers):
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    for handler in handlers:
        if handler not in root.handlers:
            root.addHandler(handler)
    root.setLevel(level)
    sys.excepthook, threading.excepthook = hooks
    sys.stdout, sys.stderr = streams


def _file_handlers() -> list[logging.handlers.RotatingFileHandler]:
    return [h for h in logging.getLogger().handlers if isinstance(h, logging.handlers.RotatingFileHandler)]


def test_log_path_lives_under_appdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert logging_setup.log_file_path() == tmp_path / "voicemod" / "logs" / "voicemod.log"


def test_gui_logging_writes_rotating_file_and_console(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    console = io.StringIO()
    monkeypatch.setattr(sys, "stdout", console)
    path = logging_setup.setup_gui_logging()
    assert path == tmp_path / "voicemod" / "logs" / "voicemod.log"
    handlers = _file_handlers()
    assert len(handlers) == 1
    assert handlers[0].maxBytes == 1_000_000 and handlers[0].backupCount == 3
    logging.getLogger("voicemod.test").info("hola desde la prueba")
    for handler in logging.getLogger().handlers:
        handler.flush()
    text = path.read_text(encoding="utf-8")
    assert "INFO voicemod.test: hola desde la prueba" in text
    assert "hola desde la prueba" in console.getvalue()


def test_windowed_exe_without_std_streams_does_not_crash(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    path = logging_setup.setup_gui_logging()
    root = logging.getLogger()
    # Sin consola: sólo el archivo (ningún StreamHandler apuntando a None).
    assert [h for h in root.handlers if type(h) is logging.StreamHandler] == []
    # print() y escrituras directas a stderr de otras bibliotecas no rompen.
    assert sys.stdout is not None and sys.stderr is not None
    print("sin consola")
    sys.stderr.write("tampoco\n")
    logging.getLogger("voicemod").warning("aviso sin consola")
    for handler in root.handlers:
        handler.flush()
    assert "aviso sin consola" in path.read_text(encoding="utf-8")


def test_unwritable_log_dir_falls_back_to_console(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    blocker = tmp_path / "voicemod"
    blocker.write_text("no soy una carpeta")  # la carpeta de logs no se puede crear
    monkeypatch.setenv("APPDATA", str(tmp_path))
    console = io.StringIO()
    monkeypatch.setattr(sys, "stdout", console)
    assert logging_setup.setup_gui_logging() is None
    assert _file_handlers() == []
    assert "No se pudo abrir el archivo de log" in console.getvalue()


def test_unhandled_exceptions_go_to_the_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    path = logging_setup.setup_gui_logging()
    try:
        raise RuntimeError("fallo en el hilo principal")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())

    def boom() -> None:
        raise ValueError("fallo en un hilo")

    worker = threading.Thread(target=boom, name="hilo-prueba")
    worker.start()
    worker.join()
    for handler in logging.getLogger().handlers:
        handler.flush()
    text = path.read_text(encoding="utf-8")
    assert "Excepción no controlada" in text and "RuntimeError: fallo en el hilo principal" in text
    assert "hilo-prueba" in text and "ValueError: fallo en un hilo" in text
    assert "Traceback" in text


def test_native_crashes_are_dumped_next_to_the_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import faulthandler

    monkeypatch.setenv("APPDATA", str(tmp_path))
    was_enabled = faulthandler.is_enabled()
    try:
        logging_setup.setup_gui_logging()
        crash = tmp_path / "voicemod" / "logs" / "voicemod-crash.log"
        assert faulthandler.is_enabled() and crash.is_file()
        faulthandler.dump_traceback(file=logging_setup._crash_file)  # type: ignore[arg-type]
        logging_setup._crash_file.flush()  # type: ignore[union-attr]
        assert "test_native_crashes_are_dumped_next_to_the_log" in crash.read_text(encoding="utf-8")
    finally:
        faulthandler.disable()
        if was_enabled:
            faulthandler.enable()


def test_keyboard_interrupt_is_not_logged_as_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    calls: list[type[BaseException]] = []
    monkeypatch.setattr(sys, "__excepthook__", lambda exc_type, *_rest: calls.append(exc_type))
    path = logging_setup.setup_gui_logging()
    sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert calls == [KeyboardInterrupt]
    assert "Excepción no controlada" not in path.read_text(encoding="utf-8")
