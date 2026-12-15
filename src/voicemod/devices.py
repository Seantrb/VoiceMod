"""Listado y búsqueda de dispositivos de audio.

Los dispositivos se identifican por nombre (los índices de PortAudio cambian al
conectar/desconectar hardware), y se prefiere WASAPI porque da menor latencia que
MME/DirectSound y no trunca los nombres a 31 caracteres.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

logger = logging.getLogger(__name__)

DeviceKind = Literal["input", "output"]

# Orden de preferencia de host APIs en Windows (de menor a mayor latencia típica).
PREFERRED_HOSTAPIS: tuple[str, ...] = ("Windows WASAPI", "Windows DirectSound", "MME")
DEFAULT_HOSTAPI = "Windows WASAPI"
DEFAULT_INPUT_HINT = "ROG Delta"
DEFAULT_OUTPUT_HINT = "CABLE Input"


@dataclass(frozen=True)
class DeviceInfo:
    """Datos de un dispositivo tal como los reporta PortAudio."""

    index: int
    name: str
    hostapi: str
    max_input_channels: int
    max_output_channels: int
    default_samplerate: float

    def supports(self, kind: DeviceKind) -> bool:
        """Indica si el dispositivo sirve como entrada o salida."""
        if kind == "input":
            return self.max_input_channels > 0
        return self.max_output_channels > 0


def parse_devices(
    raw_devices: Sequence[Mapping[str, Any]], raw_hostapis: Sequence[Mapping[str, Any]]
) -> list[DeviceInfo]:
    """Convierte la salida cruda de sounddevice en `DeviceInfo` (el índice es la posición)."""
    return [
        DeviceInfo(
            index=i,
            name=str(d["name"]),
            hostapi=str(raw_hostapis[int(d["hostapi"])]["name"]),
            max_input_channels=int(d["max_input_channels"]),
            max_output_channels=int(d["max_output_channels"]),
            default_samplerate=float(d["default_samplerate"]),
        )
        for i, d in enumerate(raw_devices)
    ]


def query_devices() -> list[DeviceInfo]:
    """Consulta los dispositivos reales del sistema."""
    import sounddevice as sd  # import diferido: los tests no necesitan PortAudio

    return parse_devices(list(sd.query_devices()), list(sd.query_hostapis()))


def filter_devices(
    devices: Sequence[DeviceInfo], kind: DeviceKind, hostapi: str | None = DEFAULT_HOSTAPI
) -> list[DeviceInfo]:
    """Filtra por tipo y host API; si la host API no existe, devuelve todas las APIs."""
    by_kind = [d for d in devices if d.supports(kind)]
    if hostapi is None:
        return by_kind
    by_api = [d for d in by_kind if d.hostapi == hostapi]
    if not by_api:
        logger.debug("Host API %r no disponible; se usan todas", hostapi)
        return by_kind
    return by_api


def find_device(
    devices: Sequence[DeviceInfo],
    fragment: str,
    preferred_hostapis: Sequence[str] = PREFERRED_HOSTAPIS,
) -> DeviceInfo | None:
    """Busca el primer dispositivo cuyo nombre contenga `fragment` (sin distinguir mayúsculas).

    Entre varias coincidencias gana la de la host API preferida.
    """
    needle = fragment.casefold()
    matches = [d for d in devices if needle in d.name.casefold()]
    if not matches:
        return None

    def rank(device: DeviceInfo) -> int:
        try:
            return preferred_hostapis.index(device.hostapi)
        except ValueError:
            return len(preferred_hostapis)

    return min(matches, key=rank)


def resolve_device(devices: Sequence[DeviceInfo], spec: str) -> DeviceInfo | None:
    """Resuelve un índice numérico o un fragmento de nombre dentro de `devices`."""
    spec = spec.strip()
    if spec.isdigit():
        wanted = int(spec)
        return next((d for d in devices if d.index == wanted), None)
    return find_device(devices, spec)
