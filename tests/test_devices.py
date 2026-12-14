"""Tests de devices.py: parseo, filtrado y búsqueda de dispositivos por nombre."""

from voicemod.devices import (
    DeviceInfo,
    filter_devices,
    find_device,
    parse_devices,
    resolve_device,
)

RAW_HOSTAPIS = [{"name": "MME"}, {"name": "Windows WASAPI"}]
RAW_DEVICES = [
    {"name": "Micrófono (ROG Delta)", "hostapi": 0, "max_input_channels": 2,
     "max_output_channels": 0, "default_samplerate": 44100.0},
    {"name": "CABLE Input (VB-Audio Virtual C", "hostapi": 0, "max_input_channels": 0,
     "max_output_channels": 2, "default_samplerate": 44100.0},
    {"name": "Micrófono (ROG Delta)", "hostapi": 1, "max_input_channels": 1,
     "max_output_channels": 0, "default_samplerate": 48000.0},
    {"name": "CABLE Input (VB-Audio Virtual Cable)", "hostapi": 1, "max_input_channels": 0,
     "max_output_channels": 2, "default_samplerate": 48000.0},
    {"name": "Audífonos (ROG Delta)", "hostapi": 1, "max_input_channels": 0,
     "max_output_channels": 2, "default_samplerate": 48000.0},
]


def _devices() -> list[DeviceInfo]:
    return parse_devices(RAW_DEVICES, RAW_HOSTAPIS)


def test_parse_devices_keeps_index_and_hostapi_name() -> None:
    devices = _devices()
    assert devices[3] == DeviceInfo(
        index=3,
        name="CABLE Input (VB-Audio Virtual Cable)",
        hostapi="Windows WASAPI",
        max_input_channels=0,
        max_output_channels=2,
        default_samplerate=48000.0,
    )


def test_filter_devices_by_kind_and_hostapi() -> None:
    inputs = filter_devices(_devices(), "input", hostapi="Windows WASAPI")
    assert [d.index for d in inputs] == [2]
    outputs = filter_devices(_devices(), "output", hostapi="Windows WASAPI")
    assert [d.index for d in outputs] == [3, 4]


def test_filter_devices_falls_back_to_all_apis_when_hostapi_missing() -> None:
    outputs = filter_devices(_devices(), "output", hostapi="ASIO")
    assert [d.index for d in outputs] == [1, 3, 4]


def test_find_device_is_case_insensitive_and_prefers_wasapi() -> None:
    found = find_device(_devices(), "rog delta")
    assert found is not None and found.index == 2
    cable = find_device(_devices(), "CABLE Input")
    assert cable is not None and cable.index == 3


def test_find_device_returns_none_when_missing() -> None:
    assert find_device(_devices(), "Inexistente") is None


def test_resolve_device_accepts_index_or_name() -> None:
    outputs = filter_devices(_devices(), "output", hostapi="Windows WASAPI")
    by_index = resolve_device(outputs, "4")
    assert by_index is not None and by_index.name == "Audífonos (ROG Delta)"
    assert resolve_device(outputs, "2") is None  # índice que no es una salida válida
    by_name = resolve_device(outputs, "cable input")
    assert by_name is not None and by_name.index == 3
