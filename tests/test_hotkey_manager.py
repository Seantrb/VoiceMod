"""Tests de hotkey_manager.py: parseo/validación de atajos globales y el envoltorio de pynput."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from voicemod.effects import PRESETS
from voicemod.hotkey_manager import (
    BYPASS_ACTION,
    DEFAULT_HOTKEYS,
    HotkeyError,
    PynputHotkeyListener,
    action_label,
    load_bindings,
    normalize_combo,
    preset_action,
    to_pynput,
    validate_binding,
)


def test_defaults_are_ctrl_alt_b_and_ctrl_alt_1_to_8_in_preset_order() -> None:
    assert DEFAULT_HOTKEYS[BYPASS_ACTION] == "Ctrl+Alt+B"
    slugs = list(PRESETS)
    assert len(slugs) == 8
    for i, slug in enumerate(slugs, start=1):
        assert DEFAULT_HOTKEYS[preset_action(slug)] == f"Ctrl+Alt+{i}"
    assert len(DEFAULT_HOTKEYS) == 9


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ctrl+alt+b", "Ctrl+Alt+B"),
        (" Alt + F5 ", "Alt+F5"),
        ("shift+control+7", "Ctrl+Shift+7"),
        ("Win+Ctrl+PageUp", "Ctrl+Win+PageUp"),
        ("alt+space", "Alt+Space"),
    ],
)
def test_normalize_combo_accepts_and_canonicalizes(text: str, expected: str) -> None:
    assert normalize_combo(text) == expected


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        ("", "vacío"),
        ("B", "Ctrl o Alt"),
        ("Shift+B", "Ctrl o Alt"),
        ("Win+B", "Ctrl o Alt"),
        ("Ctrl+Alt", "una tecla"),
        ("Ctrl+Alt+B+C", "una sola tecla"),
        ("Ctrl+Alt+Ñ", "Tecla no válida"),
        ("Ctrl++B", "Tecla no válida"),
        ("Ctrl+Ctrl+B", "repetido"),
    ],
)
def test_normalize_combo_rejects_invalid_with_spanish_message(text: str, needle: str) -> None:
    with pytest.raises(HotkeyError) as info:
        normalize_combo(text)
    assert needle in str(info.value)
    str(info.value).encode("cp1252")


def test_to_pynput_format() -> None:
    assert to_pynput("Ctrl+Alt+B") == "<ctrl>+<alt>+b"
    assert to_pynput("Ctrl+Shift+F5") == "<ctrl>+<shift>+<f5>"
    assert to_pynput("Alt+Win+1") == "<alt>+<cmd>+1"
    assert to_pynput("Ctrl+PageDown") == "<ctrl>+<page_down>"


def test_validate_binding_rejects_duplicates_naming_the_other_action() -> None:
    bindings = dict(DEFAULT_HOTKEYS)
    with pytest.raises(HotkeyError) as info:
        validate_binding(bindings, BYPASS_ACTION, "ctrl+alt+1")
    message = str(info.value)
    assert "Ctrl+Alt+1" in message and "Grave" in message
    message.encode("cp1252")
    assert bindings == DEFAULT_HOTKEYS  # no cambia nada


def test_validate_binding_allows_rebinding_the_same_action_and_returns_normalized() -> None:
    bindings = dict(DEFAULT_HOTKEYS)
    assert validate_binding(bindings, BYPASS_ACTION, "alt+b") == "Alt+B"
    # Reasignar al mismo atajo que ya tiene no es un duplicado.
    assert validate_binding(bindings, BYPASS_ACTION, "Ctrl+Alt+B") == "Ctrl+Alt+B"


def test_validate_binding_empty_combo_clears_the_hotkey() -> None:
    assert validate_binding(dict(DEFAULT_HOTKEYS), BYPASS_ACTION, "  ") == ""


def test_validate_binding_rejects_unknown_action() -> None:
    with pytest.raises(HotkeyError, match="Acción desconocida"):
        validate_binding(dict(DEFAULT_HOTKEYS), "preset:gato", "Ctrl+Alt+G")


def test_action_label() -> None:
    assert action_label(BYPASS_ACTION) == "Bypass (voz normal)"
    assert action_label(preset_action("radio")) == "Radio/Teléfono"


def test_load_bindings_keeps_valid_saved_and_ignores_invalid_or_duplicated() -> None:
    saved = {
        BYPASS_ACTION: "alt+b",                 # válido
        preset_action("grave"): "B",            # inválido: sin Ctrl/Alt
        preset_action("aguda"): "Alt+B",        # duplicado del bypass guardado
        "preset:gato": "Ctrl+Alt+G",            # acción desconocida
        preset_action("robot"): 5,              # tipo inválido
    }
    bindings = load_bindings(saved)
    assert bindings[BYPASS_ACTION] == "Alt+B"
    assert bindings[preset_action("grave")] == "Ctrl+Alt+1"
    assert bindings[preset_action("aguda")] == "Ctrl+Alt+2"
    assert bindings[preset_action("robot")] == "Ctrl+Alt+3"
    assert "preset:gato" not in bindings


def test_load_bindings_falls_back_when_saved_collides_with_a_default() -> None:
    # Guardado: el bypass en Ctrl+Alt+1, que es el atajo por defecto de Grave (sin guardar).
    bindings = load_bindings({BYPASS_ACTION: "Ctrl+Alt+1"})
    assert len(set(bindings.values())) == len(bindings)
    assert bindings[BYPASS_ACTION] == "Ctrl+Alt+1"
    assert bindings[preset_action("grave")] == ""  # sin atajo: no se duplica


class FakeGlobalHotKeys:
    instances: list[FakeGlobalHotKeys] = []

    def __init__(self, hotkeys: dict[str, Callable[[], None]]) -> None:
        self.hotkeys = hotkeys
        self.started = self.stopped = False
        FakeGlobalHotKeys.instances.append(self)

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True


def test_pynput_listener_only_forwards_actions_and_rebinds() -> None:
    FakeGlobalHotKeys.instances = []
    received: list[str] = []
    listener = PynputHotkeyListener(received.append, factory=FakeGlobalHotKeys)
    listener.start({BYPASS_ACTION: "Ctrl+Alt+B", preset_action("grave"): "Ctrl+Alt+1", preset_action("aguda"): ""})
    first = FakeGlobalHotKeys.instances[0]
    assert first.started
    assert set(first.hotkeys) == {"<ctrl>+<alt>+b", "<ctrl>+<alt>+1"}
    first.hotkeys["<ctrl>+<alt>+1"]()
    assert received == [preset_action("grave")]

    listener.rebind({BYPASS_ACTION: "Alt+F5"})
    second = FakeGlobalHotKeys.instances[1]
    assert first.stopped and second.started
    second.hotkeys["<alt>+<f5>"]()
    assert received == [preset_action("grave"), BYPASS_ACTION]
    listener.stop()
    assert second.stopped


def test_pynput_listener_failure_is_reported_not_raised() -> None:
    def broken(_hotkeys: dict[str, Any]) -> Any:
        raise OSError("sin hook de teclado")

    listener = PynputHotkeyListener(lambda _a: None, factory=broken)
    assert listener.start({BYPASS_ACTION: "Ctrl+Alt+B"}) is False
    listener.stop()
