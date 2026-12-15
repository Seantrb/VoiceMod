"""Tests del mapeo de teclas (puro) y del lector de teclado no bloqueante."""

from __future__ import annotations

import types

import pytest

from voicemod import hotkeys
from voicemod.effects import PRESETS
from voicemod.hotkeys import BypassAction, HotkeyState, KeyReader, PresetAction, handle_key


def _defaults(slug: str) -> dict[str, float]:
    return {p.name: p.default for p in PRESETS[slug].params}


@pytest.mark.parametrize(("key", "slug"), [(str(i + 1), s) for i, s in enumerate(PRESETS)])
def test_number_keys_select_presets_in_order_with_defaults(key: str, slug: str) -> None:
    action = handle_key(key, HotkeyState(preset=None, params={}, bypass=False))
    assert action == PresetAction(slug, _defaults(slug))


@pytest.mark.parametrize("key", ["b", "B", "0"])
@pytest.mark.parametrize("bypass", [False, True])
def test_bypass_keys_toggle(key: str, bypass: bool) -> None:
    assert handle_key(key, HotkeyState("grave", _defaults("grave"), bypass)) == BypassAction(not bypass)


def test_plus_minus_step_first_param() -> None:
    state = HotkeyState("grave", {"semitonos": -5.0}, False)
    assert handle_key("+", state) == PresetAction("grave", {"semitonos": -4.0})
    assert handle_key("-", state) == PresetAction("grave", {"semitonos": -6.0})
    robot = HotkeyState("robot", {"frecuencia": 80.0, "intensidad": 0.7}, False)
    assert handle_key("+", robot) == PresetAction("robot", {"frecuencia": 90.0, "intensidad": 0.7})


def test_plus_minus_stay_within_range() -> None:
    assert handle_key("+", HotkeyState("grave", {"semitonos": -1.0}, False)) is None
    assert handle_key("-", HotkeyState("grave", {"semitonos": -12.0}, False)) is None
    # Un paso que se pasaría del límite se recorta al límite.
    assert handle_key("+", HotkeyState("robot", {"frecuencia": 195.0, "intensidad": 1.0}, False)) == \
        PresetAction("robot", {"frecuencia": 200.0, "intensidad": 1.0})


def test_float_steps_do_not_drift() -> None:
    action = handle_key("+", HotkeyState("radio", {"intensidad": 0.2}, False))
    assert action == PresetAction("radio", {"intensidad": 0.3})


def test_plus_without_preset_and_unknown_keys_do_nothing() -> None:
    assert handle_key("+", HotkeyState(None, {}, False)) is None
    assert handle_key("x", HotkeyState("grave", _defaults("grave"), False)) is None
    assert handle_key("9", HotkeyState(None, {}, False)) is None


def test_key_8_selects_voz_femenina_and_plus_steps_tono() -> None:
    assert handle_key("8", HotkeyState(None, {}, False)) == PresetAction(
        "femenina", {"tono": 5.0, "formantes": 15.0, "brillo": 50.0, "aire": 20.0})
    state = HotkeyState("femenina", {"tono": 5.0, "formantes": 15.0, "brillo": 50.0, "aire": 20.0}, False)
    assert handle_key("+", state) == PresetAction(
        "femenina", {"tono": 6.0, "formantes": 15.0, "brillo": 50.0, "aire": 20.0})


def test_hotkeys_help_mentions_eight_presets() -> None:
    assert "1-8 presets" in hotkeys.HOTKEYS_HELP


@pytest.mark.parametrize("key", ["\u00b2", "\u00b9", "\u0663"])
def test_non_ascii_digits_do_nothing(key: str) -> None:
    assert handle_key(key, HotkeyState("grave", _defaults("grave"), False)) is None


class FakeMsvcrt(types.SimpleNamespace):
    def __init__(self, chars: list[str]) -> None:
        super().__init__()
        self._chars = list(chars)

    def kbhit(self) -> bool:
        return bool(self._chars)

    def getwch(self) -> str:
        return self._chars.pop(0)


def test_key_reader_reads_pending_keys_and_skips_special_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeMsvcrt(["1", "\xe0", "H", "b", "\x00", ";", "+"])
    monkeypatch.setattr(hotkeys, "msvcrt", fake)
    reader = KeyReader()
    assert reader.read_keys() == ["1", "b", "+"]
    assert reader.read_keys() == []


def test_key_reader_is_noop_without_msvcrt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hotkeys, "msvcrt", None)
    assert KeyReader().read_keys() == []
