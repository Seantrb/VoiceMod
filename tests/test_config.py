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


def test_preset_and_params_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "voicemod" / "config.json"
    cfg = AppConfig(preset="robot", preset_params={"frecuencia": 120.0, "intensidad": 0.5})
    save_config(cfg, path)
    assert load_config(path) == cfg


def test_phase1_config_without_preset_keys_still_loads(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"input_device": "Mic", "output_device": "CABLE Input", "blocksize": 256, '
                    '"sample_rate": 48000, "pitch_semitones": 5.0}', encoding="utf-8")
    cfg = load_config(path)
    assert cfg.pitch_semitones == 5.0 and cfg.input_device == "Mic"
    assert cfg.preset is None and cfg.preset_params == {}


def test_invalid_preset_params_type_falls_back_to_empty(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"preset": "robot", "preset_params": [1, 2], "blocksize": 512}', encoding="utf-8")
    cfg = load_config(path)
    assert cfg.blocksize == 512 and cfg.preset == "robot" and cfg.preset_params == {}


def test_phase3_fields_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "voicemod" / "config.json"
    cfg = AppConfig(monitor_device="Audífonos (ROG Delta)", monitor_enabled=True,
                    hotkeys={"bypass": "Alt+B"}, translucent=True)
    save_config(cfg, path)
    assert load_config(path) == cfg


def test_phase2_config_without_phase3_keys_still_loads(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"input_device": "Mic", "preset": "robot", "preset_params": {"frecuencia": 90}}',
                    encoding="utf-8")
    cfg = load_config(path)
    assert cfg.preset == "robot" and cfg.preset_params == {"frecuencia": 90.0}
    assert cfg.monitor_device is None and cfg.monitor_enabled is False
    assert cfg.hotkeys == {} and cfg.translucent is False


def test_invalid_phase3_types_fall_back_without_losing_the_rest(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"blocksize": 512, "monitor_device": 3, "monitor_enabled": "si", '
                    '"hotkeys": {"bypass": 1}, "translucent": 1}', encoding="utf-8")
    cfg = load_config(path)
    assert cfg.blocksize == 512
    assert cfg.monitor_device is None and cfg.monitor_enabled is False
    assert cfg.hotkeys == {} and cfg.translucent is False
