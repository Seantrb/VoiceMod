"""Tests del ciclo de vida de AudioEngine con un `sounddevice` falso (sin dispositivos reales)."""

from __future__ import annotations

import sys
import types
from collections.abc import Callable
from typing import Any

import pytest

from voicemod import audio_engine
from voicemod.audio_engine import AudioEngine, AudioEngineError, Endpoint
from voicemod.effects import EffectChain

MIC = Endpoint(index=1, name="Mic (ROG Delta)", wasapi=False)
CABLE = Endpoint(index=2, name="CABLE Input (VB-Audio Virtual Cable)", wasapi=False)


class FakePortAudioError(Exception):
    """Equivalente falso de sounddevice.PortAudioError."""


class FakeStream:
    """Stream falso: registra su estado y simula el finished_callback al detenerse."""

    def __init__(self, registry: FakeSoundDevice, kind: str, **kwargs: Any) -> None:
        self.kind = kind
        self.device = kwargs["device"]
        self.finished_callback: Callable[[], None] = kwargs["finished_callback"]
        self.callback = kwargs["callback"]
        self.latency = 0.02
        self.active = False
        self.closed = False
        self._registry = registry
        registry.created.append(self)

    def start(self) -> None:
        action = self._registry.on_start.get((self.kind, self.device))
        if action is not None:
            action()
        self.active = True

    def stop(self) -> None:
        if self.active:
            self.active = False
            self.finished_callback()  # PortAudio avisa al terminar, incluso en un stop pedido

    def close(self) -> None:
        self.closed = True


class FakeSoundDevice(types.ModuleType):
    """Módulo `sounddevice` falso con ganchos para inyectar fallos."""

    def __init__(self) -> None:
        super().__init__("sounddevice")
        self.PortAudioError = FakePortAudioError
        self.created: list[FakeStream] = []
        self.on_start: dict[tuple[str, int], Callable[[], None]] = {}
        self.on_create: dict[tuple[str, int], Callable[[], None]] = {}

    def _make(self, kind: str, **kwargs: Any) -> FakeStream:
        action = self.on_create.get((kind, kwargs["device"]))
        if action is not None:
            action()
        return FakeStream(self, kind, **kwargs)

    def OutputStream(self, **kwargs: Any) -> FakeStream:  # noqa: N802 - imita la API real
        return self._make("output", **kwargs)

    def InputStream(self, **kwargs: Any) -> FakeStream:  # noqa: N802 - imita la API real
        return self._make("input", **kwargs)

    def WasapiSettings(self, **kwargs: Any) -> dict[str, Any]:  # noqa: N802 - imita la API real
        return kwargs

    def open_streams(self) -> list[FakeStream]:
        return [s for s in self.created if not s.closed]


@pytest.fixture
def fake_sd(monkeypatch: pytest.MonkeyPatch) -> FakeSoundDevice:
    fake = FakeSoundDevice()
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    return fake


def _engine() -> AudioEngine:
    return AudioEngine(MIC, [CABLE], sample_rate=48000, blocksize=256, chain=EffectChain())


def _raise(exc: BaseException) -> Callable[[], None]:
    def action() -> None:
        raise exc

    return action


def test_clean_start_and_stop_reports_healthy(fake_sd: FakeSoundDevice) -> None:
    engine = _engine()
    engine.start()
    assert len(fake_sd.open_streams()) == 2
    assert engine.check_health() is None
    engine.stop()
    assert fake_sd.open_streams() == []
    assert engine.check_health() is None


def test_unexpected_finish_names_the_device(fake_sd: FakeSoundDevice) -> None:
    engine = _engine()
    engine.start()
    mic_stream = next(s for s in fake_sd.created if s.kind == "input")
    mic_stream.active = False
    mic_stream.finished_callback()  # el micrófono se desconectó
    problem = engine.check_health()
    assert problem is not None and MIC.name in problem
    engine.stop()
    # Un fallo inesperado sigue reportándose después de detener.
    assert engine.check_health() == problem


def test_portaudio_error_on_mic_start_closes_everything(fake_sd: FakeSoundDevice) -> None:
    fake_sd.on_start[("input", MIC.index)] = _raise(FakePortAudioError("Device unavailable"))
    engine = _engine()
    with pytest.raises(AudioEngineError, match="No se pudo abrir el audio"):
        engine.start()
    assert len(fake_sd.created) == 2
    assert fake_sd.open_streams() == []
    assert engine.check_health() is None


def test_unexpected_exception_on_creation_closes_everything(fake_sd: FakeSoundDevice) -> None:
    fake_sd.on_create[("input", MIC.index)] = _raise(ValueError("No input device matching 1"))
    engine = _engine()
    with pytest.raises(AudioEngineError, match="No input device matching 1"):
        engine.start()
    assert len(fake_sd.created) == 1  # la salida alcanzó a crearse
    assert fake_sd.open_streams() == []


def test_ctrl_c_during_start_is_reraised_and_closes_everything(fake_sd: FakeSoundDevice) -> None:
    fake_sd.on_start[("input", MIC.index)] = _raise(KeyboardInterrupt())
    engine = _engine()
    with pytest.raises(KeyboardInterrupt):
        engine.start()
    assert len(fake_sd.created) == 2
    assert fake_sd.open_streams() == []


def test_inactive_output_stream_is_reported_by_name(fake_sd: FakeSoundDevice) -> None:
    engine = _engine()
    engine.start()
    out_stream = next(s for s in fake_sd.created if s.kind == "output")
    out_stream.active = False  # terminó sin finished_callback
    problem = engine.check_health()
    assert problem is not None and CABLE.name in problem
    engine.stop()


def test_slow_stream_start_is_not_reported_as_disconnected(
    fake_sd: FakeSoundDevice, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [1000.0]
    # Reloj controlado sólo dentro de audio_engine (no se toca el módulo time global).
    monkeypatch.setattr(audio_engine, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))

    def slow_start() -> None:
        clock[0] += audio_engine.INPUT_TIMEOUT_S + 1.0  # WASAPI tarda en arrancar

    fake_sd.on_start[("output", CABLE.index)] = slow_start
    engine = _engine()
    engine.start()
    assert engine.check_health() is None
    engine.stop()


def test_latency_report_follows_active_chain_and_bypass(fake_sd: FakeSoundDevice) -> None:
    from voicemod.effects import build_pitch_chain

    engine = _engine()
    engine.start()
    assert engine.latency_report().effect_ms == 0.0
    engine.set_chain(build_pitch_chain(5, 48000, 256))
    assert engine.latency_report().effect_ms > 0.0
    engine.set_bypass(True)
    assert engine.bypass is True
    assert engine.latency_report().effect_ms == 0.0
    engine.set_bypass(False)
    assert engine.latency_report().effect_ms > 0.0
    engine.stop()


def _feed(fake_sd: FakeSoundDevice, value: float, blocks: int) -> None:
    import numpy as np

    mic_stream = next(s for s in fake_sd.created if s.kind == "input" and not s.closed)
    for _ in range(blocks):
        mic_stream.callback(np.full((256, 1), value, dtype=np.float32), 256, None, None)


def _pull(fake_sd: FakeSoundDevice) -> Any:
    import numpy as np

    out = np.zeros((256, 1), dtype=np.float32)
    next(s for s in fake_sd.created if s.kind == "output" and not s.closed).callback(out, 256, None, None)
    return out


def test_restart_clears_error_counters_and_stale_audio(fake_sd: FakeSoundDevice) -> None:
    import numpy as np

    engine = _engine()
    engine.start()
    _feed(fake_sd, 0.25, 3)
    _pull(fake_sd)
    for _ in range(3):
        _pull(fake_sd)  # falta audio: underrun
    mic_stream = next(s for s in fake_sd.created if s.kind == "input")
    mic_stream.callback(np.zeros((256, 1), dtype=np.float32), 256, None, "input overflow")
    _feed(fake_sd, 0.25, 4)  # audio viejo que queda en el ring
    mic_stream.active = False
    mic_stream.finished_callback()  # el micrófono se desconectó
    assert engine.check_health() is not None
    assert engine.underruns > 0 and engine.status_flags == 1
    engine.stop()

    engine.start()
    assert engine.check_health() is None
    assert (engine.underruns, engine.overruns, engine.callback_errors, engine.status_flags) == (0, 0, 0, 0)
    _feed(fake_sd, 0.5, 3)
    assert np.allclose(_pull(fake_sd), 0.5)  # nada de la sesión anterior
    engine.stop()


def test_late_finish_of_a_previous_session_stream_is_ignored(fake_sd: FakeSoundDevice) -> None:
    engine = _engine()
    engine.start()
    old_mic = next(s for s in fake_sd.created if s.kind == "input")
    engine.stop()
    engine.start()
    old_mic.finished_callback()  # PortAudio avisa tarde del stream de la sesión anterior
    assert engine.check_health() is None
    engine.stop()


def test_input_callback_goes_through_the_switcher(fake_sd: FakeSoundDevice) -> None:
    import numpy as np

    engine = _engine()
    engine.start()
    mic_stream = next(s for s in fake_sd.created if s.kind == "input")
    indata = np.full((256, 1), 0.25, dtype=np.float32)
    for _ in range(3):
        mic_stream.callback(indata, 256, None, None)
    out = np.zeros((256, 1), dtype=np.float32)
    out_stream = next(s for s in fake_sd.created if s.kind == "output")
    out_stream.callback(out, 256, None, None)
    assert engine.callback_errors == 0
    assert np.allclose(out, 0.25)
    engine.stop()
