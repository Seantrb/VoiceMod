"""Tests de config.py: ruta en %APPDATA% y guardado/carga tolerante a errores."""

from pathlib import Path

import pytest

from voicemod.config import AppConfig, config_path, load_config, save_config


def test_config_path_uses_appdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert config_path() == tmp_path / "voicemod" / "config.json"


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "voicemod" / "config.json"
    cfg = AppConfig(input_device="Micrófono (ROG Delta)", output_device="CABLE Input",
                    blocksize=128, sample_rate=44100, pitch_semitones=-3.5)
    save_config(cfg, path)
    assert load_config(path) == cfg


def test_load_missing_file_returns_defaults(tmp_path: Path) -> None:
    assert load_config(tmp_path / "nope.json") == AppConfig()


def test_load_corrupt_file_returns_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text("{no es json", encoding="utf-8")
    assert load_config(path) == AppConfig()


def test_load_ignores_unknown_keys(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"blocksize": 512, "otra_cosa": 1}', encoding="utf-8")
    assert load_config(path) == AppConfig(blocksize=512)
