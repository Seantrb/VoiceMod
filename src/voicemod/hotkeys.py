"""Atajos de teclado de la consola (Fase 2).

- `handle_key` es una función pura: tecla + estado -> acción (fácil de testear).
- `KeyReader` lee teclas sin bloquear con `msvcrt` (sólo Windows; en otros sistemas no hace nada).

Teclas: 1-7 eligen un preset (en el orden de `PRESETS`, con parámetros por defecto),
b/0 activan o desactivan el bypass, +/- mueven el primer parámetro del preset un paso.
El atajo global (pynput) llega en la Fase 3.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import ModuleType

from voicemod.effects import PRESETS

logger = logging.getLogger(__name__)

try:  # msvcrt sólo existe en Windows
    import msvcrt as _msvcrt

    msvcrt: ModuleType | None = _msvcrt
except ImportError:  # pragma: no cover - depende del sistema
    msvcrt = None

HOTKEYS_HELP = "Teclas: 1-7 presets | b/0 bypass | +/- ajustar parámetro | Ctrl+C salir"

# Prefijos de teclas especiales (flechas, F1...) en msvcrt: les sigue un segundo código.
_SPECIAL_PREFIXES = ("\x00", "\xe0")


@dataclass(frozen=True)
class HotkeyState:
    """Estado actual visto por los atajos: preset (None = modo tono de la Fase 1) y bypass."""

    preset: str | None
    params: Mapping[str, float] = field(default_factory=dict)
    bypass: bool = False


@dataclass(frozen=True)
class PresetAction:
    """Elegir `slug` con estos parámetros (ya validados y dentro de rango)."""

    slug: str
    params: dict[str, float]


@dataclass(frozen=True)
class BypassAction:
    """Activar (True) o desactivar (False) el bypass."""

    enabled: bool


Action = PresetAction | BypassAction | None


def handle_key(key: str, state: HotkeyState) -> Action:
    """Traduce una tecla a una acción; devuelve None si la tecla no cambia nada."""
    slugs = list(PRESETS)
    # Sólo dígitos ASCII: '²' o '٣' también son isdigit() pero int() falla o no es la tecla 1-7.
    if len(key) == 1 and "1" <= key <= "9" and int(key) <= len(slugs):
        spec = PRESETS[slugs[int(key) - 1]]
        return PresetAction(spec.slug, {p.name: float(p.default) for p in spec.params})
    if key.lower() == "b" or key == "0":
        return BypassAction(not state.bypass)
    if key in ("+", "-") and state.preset in PRESETS:
        spec = PRESETS[state.preset]
        first = spec.params[0]
        params = {p.name: float(state.params.get(p.name, p.default)) for p in spec.params}
        current = params[first.name]
        delta = first.step if key == "+" else -first.step
        # Redondeo para que 0.1 + 0.2 no quede en 0.30000000000000004; luego se recorta al rango.
        value = min(max(round(current + delta, 6), first.minimum), first.maximum)
        if value == current:
            return None
        params[first.name] = float(value)
        return PresetAction(spec.slug, params)
    return None


class KeyReader:
    """Lector de teclado no bloqueante para la consola de Windows."""

    def read_keys(self) -> list[str]:
        """Devuelve las teclas pulsadas desde la última llamada (vacío si no hay o no es Windows)."""
        if msvcrt is None:
            return []
        keys: list[str] = []
        while msvcrt.kbhit():
            char = msvcrt.getwch()
            if char in _SPECIAL_PREFIXES:
                if msvcrt.kbhit():
                    msvcrt.getwch()  # descartar el código de la tecla especial
                continue
            keys.append(char)
        return keys
