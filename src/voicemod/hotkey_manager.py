"""Atajos de teclado globales (Fase 3): parseo, validación y escucha con pynput.

- Las combinaciones se guardan normalizadas, p. ej. "Ctrl+Alt+B" (modificadores en orden fijo
  Ctrl, Alt, Shift, Win y una sola tecla). Deben incluir Ctrl o Alt para no robarle teclas
  normales a otras apps. "" significa "sin atajo".
- Acciones: "bypass" (alterna la voz normal) y "preset:<slug>" (elige ese preset).
- `PynputHotkeyListener` envuelve `pynput.keyboard.GlobalHotKeys`. Su hilo sólo llama a
  `on_action(acción)` (que encola en el controlador): nunca toca el motor de audio.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from voicemod.effects import PRESETS

logger = logging.getLogger(__name__)

BYPASS_ACTION = "bypass"
_PRESET_PREFIX = "preset:"


class HotkeyError(ValueError):
    """Combinación o asignación inválida (mensaje en español para el usuario)."""


def preset_action(slug: str) -> str:
    """Acción que elige el preset `slug`."""
    return f"{_PRESET_PREFIX}{slug}"


def preset_from_action(action: str) -> str | None:
    """Slug del preset de una acción "preset:<slug>" (None si no es una acción de preset válida)."""
    if action.startswith(_PRESET_PREFIX):
        slug = action[len(_PRESET_PREFIX):]
        return slug if slug in PRESETS else None
    return None


# Por defecto: Ctrl+Alt+B bypass y Ctrl+Alt+1..8 los presets en el orden de `PRESETS`.
DEFAULT_HOTKEYS: dict[str, str] = {
    BYPASS_ACTION: "Ctrl+Alt+B",
    **{preset_action(slug): f"Ctrl+Alt+{i}" for i, slug in enumerate(PRESETS, start=1)},
}


def action_label(action: str) -> str:
    """Nombre visible de una acción (para mensajes y la ventana)."""
    if action == BYPASS_ACTION:
        return "Bypass (voz normal)"
    slug = preset_from_action(action)
    if slug is not None:
        return PRESETS[slug].label
    raise HotkeyError(f"Acción desconocida '{action}'.")


# Modificadores aceptados (en minúsculas) -> nombre normalizado.
_MODIFIERS = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift",
              "win": "Win", "windows": "Win", "cmd": "Win", "super": "Win"}
_MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Win")
_PYNPUT_MODIFIERS = {"Ctrl": "<ctrl>", "Alt": "<alt>", "Shift": "<shift>", "Win": "<cmd>"}
# Teclas con nombre: nombre normalizado -> nombre en pynput.
_NAMED_KEYS = {"Space": "space", "Tab": "tab", "Insert": "insert", "Delete": "delete", "Home": "home",
               "End": "end", "PageUp": "page_up", "PageDown": "page_down", "Up": "up", "Down": "down",
               "Left": "left", "Right": "right", "Pause": "pause"}
_NAMED_LOOKUP = {name.lower(): name for name in _NAMED_KEYS}
_FKEYS = {f"f{i}": f"F{i}" for i in range(1, 25)}


def _normalize_key(raw: str) -> str:
    lower = raw.lower()
    if len(raw) == 1 and raw.isascii() and raw.isalnum():
        return raw.upper()
    if lower in _FKEYS:
        return _FKEYS[lower]
    if lower in _NAMED_LOOKUP:
        return _NAMED_LOOKUP[lower]
    raise HotkeyError(
        f"Tecla no válida '{raw}': usa una letra (A-Z), un número (0-9), F1-F24 o "
        f"{', '.join(_NAMED_KEYS)}."
    )


def normalize_combo(text: str) -> str:
    """Valida una combinación y la devuelve normalizada ("ctrl+alt+b" -> "Ctrl+Alt+B")."""
    if not text or not text.strip():
        raise HotkeyError("El atajo está vacío: escribe una combinación como Ctrl+Alt+B.")
    parts = [p.strip() for p in text.split("+")]
    modifiers: list[str] = []
    keys: list[str] = []
    for part in parts:
        modifier = _MODIFIERS.get(part.lower())
        if modifier is not None:
            if modifier in modifiers:
                raise HotkeyError(f"El modificador {modifier} está repetido en '{text.strip()}'.")
            modifiers.append(modifier)
        else:
            keys.append(_normalize_key(part))
    if "Ctrl" not in modifiers and "Alt" not in modifiers:
        raise HotkeyError(
            f"El atajo '{text.strip()}' debe incluir Ctrl o Alt (p. ej. Ctrl+Alt+B) para no "
            "interferir con la escritura normal."
        )
    if not keys:
        raise HotkeyError(f"Al atajo '{text.strip()}' le falta una tecla (p. ej. Ctrl+Alt+B).")
    if len(keys) > 1:
        raise HotkeyError(f"El atajo '{text.strip()}' debe tener una sola tecla además de los modificadores.")
    ordered = [m for m in _MODIFIER_ORDER if m in modifiers]
    return "+".join([*ordered, keys[0]])


def to_pynput(combo: str) -> str:
    """Convierte una combinación normalizada al formato de `pynput.keyboard.HotKey.parse`."""
    parts = normalize_combo(combo).split("+")
    *modifiers, key = parts
    if key in _NAMED_KEYS:
        key_text = f"<{_NAMED_KEYS[key]}>"
    elif key.lower() in _FKEYS:
        key_text = f"<{key.lower()}>"
    else:
        key_text = key.lower()
    return "+".join([*(_PYNPUT_MODIFIERS[m] for m in modifiers), key_text])


def validate_binding(bindings: Mapping[str, str], action: str, combo: str) -> str:
    """Valida asignar `combo` a `action`; devuelve la combinación normalizada ("" = sin atajo).

    Rechaza acciones desconocidas, combinaciones inválidas y duplicados con otra acción.
    No modifica `bindings`.
    """
    if action not in DEFAULT_HOTKEYS:
        raise HotkeyError(f"Acción desconocida '{action}'.")
    if not combo or not combo.strip():
        return ""
    normalized = normalize_combo(combo)
    for other, other_combo in bindings.items():
        if other != action and other_combo == normalized:
            raise HotkeyError(f"El atajo {normalized} ya está asignado a '{action_label(other)}'.")
    return normalized


def load_bindings(saved: Mapping[str, Any] | None) -> dict[str, str]:
    """Atajos efectivos: los por defecto, pisados por los guardados válidos.

    Se ignoran (con aviso) acciones desconocidas, combinaciones inválidas y duplicados. Si un
    guardado choca con el atajo por defecto de otra acción, ésta queda sin atajo.
    """
    bindings = dict(DEFAULT_HOTKEYS)
    accepted: dict[str, str] = {}
    for action, combo in (saved or {}).items():
        if action not in DEFAULT_HOTKEYS or not isinstance(combo, str):
            logger.warning("Se ignora el atajo guardado para '%s'.", action)
            continue
        try:
            normalized = normalize_combo(combo) if combo.strip() else ""
        except HotkeyError as exc:
            logger.warning("Se ignora el atajo guardado para '%s': %s", action, exc)
            continue
        if normalized and normalized in accepted.values():
            logger.warning("Se ignora el atajo guardado %s para '%s': está repetido.", normalized, action)
            continue
        accepted[action] = normalized
    bindings.update(accepted)
    # Un atajo por defecto que choca con uno guardado queda libre.
    for action, combo in bindings.items():
        if action not in accepted and combo and combo in accepted.values():
            bindings[action] = ""
    return bindings


class HotkeyListener(Protocol):
    """Interfaz del escucha de atajos globales (permite reemplazar pynput en tests)."""

    def start(self, bindings: Mapping[str, str]) -> bool: ...

    def rebind(self, bindings: Mapping[str, str]) -> bool: ...

    def stop(self) -> None: ...


def _default_factory(hotkeys: dict[str, Callable[[], None]]) -> Any:
    from pynput import keyboard  # import diferido: sólo con la ventana

    return keyboard.GlobalHotKeys(hotkeys)


class PynputHotkeyListener:
    """Atajos globales con `pynput.keyboard.GlobalHotKeys` (hilo propio de pynput).

    El hilo del listener sólo llama a `on_action(acción)`; el controlador la encola y la ejecuta
    en su propio hilo. Reasignar atajos detiene el listener y crea uno nuevo.
    """

    def __init__(self, on_action: Callable[[str], None],
                 factory: Callable[[dict[str, Callable[[], None]]], Any] = _default_factory) -> None:
        self._on_action = on_action
        self._factory = factory
        self._listener: Any = None

    def start(self, bindings: Mapping[str, str]) -> bool:
        """Empieza a escuchar; False (con aviso en el log) si pynput no puede engancharse."""
        self.stop()
        hotkeys = {to_pynput(combo): self._callback(action) for action, combo in bindings.items() if combo}
        if not hotkeys:
            return True
        try:
            listener = self._factory(hotkeys)
            listener.start()
        except Exception as exc:  # noqa: BLE001 - sin atajos la app sigue funcionando
            logger.warning("No se pudieron activar los atajos globales: %s", exc)
            return False
        self._listener = listener
        logger.debug("Atajos globales activos: %s", ", ".join(hotkeys))
        return True

    def rebind(self, bindings: Mapping[str, str]) -> bool:
        return self.start(bindings)

    def stop(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.stop()
            except Exception:  # noqa: BLE001 - al cerrar no importa el motivo
                logger.debug("Error al detener los atajos", exc_info=True)

    def _callback(self, action: str) -> Callable[[], None]:
        def fire() -> None:
            self._on_action(action)

        return fire
