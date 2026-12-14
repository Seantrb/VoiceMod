"""Tests de la CLI de la Fase 1 (main.py) sin abrir dispositivos reales."""

from pathlib import Path

import pytest

from voicemod import main as cli
from voicemod.devices import DeviceInfo, parse_devices

from .test_devices import RAW_DEVICES, RAW_HOSTAPIS


def _no_cable() -> list[DeviceInfo]:
    raw = [d for d in RAW_DEVICES if "CABLE" not in d["name"]]
    return parse_devices(raw, RAW_HOSTAPIS)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(cli, "query_devices", lambda: parse_devices(RAW_DEVICES, RAW_HOSTAPIS))

    def _forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("no debe abrirse audio en este test")

    monkeypatch.setattr(cli, "AudioEngine", _forbidden)


def test_list_devices_shows_wasapi_inputs_and_outputs(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--list-devices"]) == 0
    out = capsys.readouterr().out
    assert "[2] Micrófono (ROG Delta)" in out
    assert "[3] CABLE Input (VB-Audio Virtual Cable)" in out
    assert "[4] Audífonos (ROG Delta)" in out
    assert "VB-Audio Virtual C\n" not in out  # el duplicado MME truncado no se lista


def test_missing_vb_cable_gives_clear_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(cli, "query_devices", _no_cable)
    assert cli.main(["--yes"]) == 2
    out = capsys.readouterr().out
    assert "VB-Cable" in out
    assert "https://vb-audio.com/Cable/" in out
    assert not (tmp_path / "voicemod" / "config.json").exists()


def test_missing_microphone_gives_clear_message(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--yes", "--input", "Yeti"]) == 2
    assert "No se encontró el micrófono 'Yeti'" in capsys.readouterr().out


def test_invalid_pitch_is_rejected(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--yes", "--pitch", "40"]) == 2
    assert "semitonos" in capsys.readouterr().out
