"""Tests de resources.py: rutas de ui/ y del icono en desarrollo y dentro del .exe (PyInstaller)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from voicemod import resources

PACKAGE_DIR = Path(resources.__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent.parent


def test_development_paths_point_into_the_package_and_assets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert resources.is_frozen() is False
    assert resources.resource_root() == PACKAGE_DIR
    assert resources.ui_index() == PACKAGE_DIR / "ui" / "index.html"
    assert resources.ui_index().is_file()
    assert resources.app_icon_path() == REPO_ROOT / "assets" / "voicemod.ico"


def test_frozen_paths_use_meipass(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    bundle = tmp_path / "_MEI1234"
    (bundle / "voicemod" / "ui").mkdir(parents=True)
    (bundle / "voicemod" / "voicemod.ico").write_bytes(b"ico")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    assert resources.is_frozen() is True
    assert resources.resource_root() == bundle / "voicemod"
    assert resources.ui_index() == bundle / "voicemod" / "ui" / "index.html"
    assert resources.app_icon_path() == bundle / "voicemod" / "voicemod.ico"


def test_missing_icon_returns_none(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resources.app_icon_path() is None
