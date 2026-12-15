"""Tests del empaquetado (Fase 4): argumentos de PyInstaller, script de entrada e icono."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS = REPO_ROOT / "tools"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"tools_{name}", TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def build_exe() -> ModuleType:
    return _load("build_exe")


def _values(args: list[str], option: str) -> list[str]:
    return [args[i + 1] for i, a in enumerate(args) if a == option]


def test_pyinstaller_args_onefile_windowed_named_with_icon(build_exe: ModuleType) -> None:
    args = build_exe.pyinstaller_args(REPO_ROOT)
    assert args[0] == str(REPO_ROOT / "tools" / "voicemod_entry.py")
    for flag in ("--onefile", "--windowed", "--noconfirm", "--clean"):
        assert flag in args
    assert "--console" not in args and "--onedir" not in args
    assert _values(args, "--name") == ["VoiceMod"]
    assert _values(args, "--icon") == [str(REPO_ROOT / "assets" / "voicemod.ico")]
    assert _values(args, "--distpath") == [str(REPO_ROOT / "dist")]
    assert _values(args, "--workpath") == [str(REPO_ROOT / "build")]
    # El .spec generado va a build/ (ignorado): nunca queda un .spec en la raíz del repo.
    assert _values(args, "--specpath") == [str(REPO_ROOT / "build")]
    assert _values(args, "--paths") == [str(REPO_ROOT / "src")]


def test_pyinstaller_args_bundle_ui_and_icon_inside_the_package(build_exe: ModuleType) -> None:
    data = _values(build_exe.pyinstaller_args(REPO_ROOT), "--add-data")
    assert f"{REPO_ROOT / 'src' / 'voicemod' / 'ui'}{os.pathsep}voicemod/ui" in data
    assert f"{REPO_ROOT / 'assets' / 'voicemod.ico'}{os.pathsep}voicemod" in data


def test_pyinstaller_args_include_native_backends(build_exe: ModuleType) -> None:
    args = build_exe.pyinstaller_args(REPO_ROOT)
    hidden = set(_values(args, "--hidden-import"))
    assert {"webview.platforms.winforms", "webview.platforms.edgechromium", "clr", "pythonnet", "clr_loader",
            "pystray._win32", "pynput.keyboard._win32", "pynput.mouse._win32", "pywinstyles",
            "pedalboard_native"} <= hidden
    collected = set(_values(args, "--collect-all"))
    assert {"pedalboard", "webview", "_sounddevice_data"} <= collected
    assert "tkinter" in _values(args, "--exclude-module")


def test_entry_script_calls_the_gui_launcher() -> None:
    source = (TOOLS / "voicemod_entry.py").read_text(encoding="utf-8")
    assert "from voicemod.main import launch_gui" in source
    assert "sys.exit(launch_gui())" in source
    assert "-m" not in source.split('"""')[-1]


def test_build_path_puts_system32_first(build_exe: ModuleType) -> None:
    # Con otra carpeta antes en el PATH (p. ej. el emulador de Android) PyInstaller copiaba un
    # MSVCP140.dll viejo y el .exe se caía con acceso inválido dentro de pedalboard.
    current = os.pathsep.join([r"C:\Android\emulator", r"C:\Windows\system32", r"C:\Tools"])
    result = build_exe.build_path(current, r"C:\Windows").split(os.pathsep)
    assert result[:2] == [r"C:\Windows\System32", r"C:\Windows"]
    assert result[2:] == [r"C:\Android\emulator", r"C:\Tools"]  # sin duplicar System32


def test_format_size_in_megabytes(build_exe: ModuleType) -> None:
    assert build_exe.format_size(0) == "0.0 MB"
    assert build_exe.format_size(52_428_800) == "50.0 MB"


def test_committed_icon_has_all_sizes() -> None:
    from PIL import Image

    with Image.open(REPO_ROOT / "assets" / "voicemod.ico") as icon:
        sizes = icon.info["sizes"]
    for side in (16, 24, 32, 48, 64, 128, 256):
        assert (side, side) in sizes


def test_make_icon_writes_a_multi_size_ico(tmp_path: Path) -> None:
    from PIL import Image

    make_icon = _load("make_icon")
    target = tmp_path / "out" / "voicemod.ico"
    assert make_icon.write_icon(target) == target
    with Image.open(target) as icon:
        assert {(16, 16), (256, 256)} <= set(icon.info["sizes"])
