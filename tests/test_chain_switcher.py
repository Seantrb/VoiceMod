"""Tests del cambio de cadena en caliente (crossfade) y del bypass."""

from __future__ import annotations

import tracemalloc

import numpy as np

from voicemod.audio_engine import ChainSwitcher
from voicemod.effects import EffectChain

SR = 48000
BLOCK = 256
FADE = round(SR * 0.030)


class ConstStage:
    """Etapa falsa que siempre devuelve un valor constante (buffer preasignado)."""

    def __init__(self, value: float, max_block: int = 8192) -> None:
        self._buf = np.full(max_block, value, dtype=np.float32)
        self.calls = 0

    @property
    def latency_samples(self) -> int:
        return 0

    def process(self, block: np.ndarray) -> np.ndarray:
        self.calls += 1
        return self._buf[: len(block)]


def _const_chain(value: float) -> tuple[EffectChain, ConstStage]:
    stage = ConstStage(value)
    return EffectChain([stage]), stage


def _run(switcher: ChainSwitcher, blocks: int, value: float = 0.1, block: int = BLOCK) -> np.ndarray:
    x = np.full(block, value, dtype=np.float32)
    return np.concatenate([switcher.process(x).copy() for _ in range(blocks)])


def test_switch_crossfades_gradually_over_30_ms() -> None:
    plus, _ = _const_chain(0.5)
    minus, _ = _const_chain(-0.5)
    switcher = ChainSwitcher(plus, SR, BLOCK)
    assert np.allclose(_run(switcher, 2), 0.5)
    switcher.request(minus)
    out = _run(switcher, 12)
    steps = np.abs(np.diff(np.concatenate([[0.5], out])))
    assert steps.max() < 0.01  # muy por debajo del salto de 1,0
    reached = int(np.argmax(out <= -0.5 + 1e-6))
    assert abs(reached + 1 - FADE) <= 1  # ~30 ms a 48 kHz
    assert np.all(np.diff(out[:reached + 1]) <= 1e-7)  # monótono
    assert np.allclose(out[reached:], -0.5)
    assert switcher.active_chain is minus


def test_requests_during_fade_queue_and_latest_wins() -> None:
    a, _ = _const_chain(0.5)
    b, _ = _const_chain(-0.5)
    c, c_stage = _const_chain(0.25)
    d, _ = _const_chain(0.75)
    switcher = ChainSwitcher(a, SR, BLOCK)
    switcher.request(b)
    first = _run(switcher, 2)  # a mitad del fade a -0.5
    assert -0.5 < first[-1] < 0.5
    switcher.request(c)
    switcher.request(d)
    assert switcher.active_chain is d
    rest = _run(switcher, 20)
    assert c_stage.calls == 0  # el pedido intermedio nunca suena
    # Primero termina el fade a -0.5 y recién después va hacia 0.75.
    lowest = int(np.argmin(rest))
    assert rest[lowest] == np.float32(-0.5)
    assert np.all(np.diff(rest[lowest:]) >= -1e-7)
    assert np.allclose(rest[-BLOCK:], 0.75)


def test_requesting_the_current_chain_is_a_noop() -> None:
    a, stage = _const_chain(0.5)
    switcher = ChainSwitcher(a, SR, BLOCK)
    switcher.request(a)
    _run(switcher, 3)
    assert stage.calls == 3


def test_bypass_crossfades_to_dry_and_restores_previous_chain() -> None:
    a, _ = _const_chain(0.5)
    b, _ = _const_chain(-0.5)
    switcher = ChainSwitcher(a, SR, BLOCK)
    switcher.set_bypass(True)
    assert switcher.bypass is True
    out = _run(switcher, 10, value=0.1)
    assert np.abs(np.diff(out)).max() < 0.01
    assert np.allclose(out[-BLOCK:], 0.1)
    assert switcher.active_chain.latency_samples == 0
    switcher.set_bypass(False)
    assert np.allclose(_run(switcher, 10)[-BLOCK:], 0.5)
    # Una cadena elegida durante el bypass queda guardada y suena al quitarlo.
    switcher.set_bypass(True)
    switcher.request(b)
    assert np.allclose(_run(switcher, 10)[-BLOCK:], 0.1)
    switcher.set_bypass(False)
    assert np.allclose(_run(switcher, 10)[-BLOCK:], -0.5)


def test_process_does_not_allocate_per_block() -> None:
    big = 4096
    a, _ = _const_chain(0.5)
    b, _ = _const_chain(-0.5)
    switcher = ChainSwitcher(a, SR, big, fade_ms=1000.0)
    x = np.full(big, 0.1, dtype=np.float32)
    switcher.process(x)
    switcher.request(b)
    switcher.process(x)  # entra al fade
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        for _ in range(5):
            switcher.process(x)  # durante el fade (ambas cadenas)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak - before < big * 4 // 4  # mucho menos que un bloque float32


# --- D1: la cadena que vuelve del bypass arranca sin estado viejo ----------------------


def test_returning_from_bypass_does_not_replay_stale_tail() -> None:
    from voicemod.effects import build_preset

    switcher = ChainSwitcher(build_preset("eco", None, SR, BLOCK), SR, BLOCK)
    rng = np.random.default_rng(3)
    for _ in range(180):
        switcher.process((0.1 * rng.uniform(-1, 1, BLOCK)).astype(np.float32))
    silence = np.zeros(BLOCK, dtype=np.float32)
    switcher.set_bypass(True)
    for _ in range(400):
        switcher.process(silence)
    switcher.set_bypass(False)
    after = np.concatenate([switcher.process(silence).copy() for _ in range(150)])
    assert np.max(np.abs(after)) < 1e-3


def test_effect_chain_reset_clears_stage_state() -> None:
    from voicemod.effects import build_preset

    for slug in ("eco", "aguda", "robot"):
        chain = build_preset(slug, None, SR, BLOCK)
        rng = np.random.default_rng(4)
        for _ in range(50):
            chain.process((0.5 * rng.uniform(-1, 1, BLOCK)).astype(np.float32))
        chain.reset()
        silence = np.zeros(BLOCK, dtype=np.float32)
        out = np.concatenate([chain.process(silence).copy() for _ in range(20)])
        assert np.max(np.abs(out)) < 1e-6, slug


# --- A1: sin hueco de volumen al cambiar a una cadena con latencia ------------------------


def test_switch_between_pitch_chains_keeps_level() -> None:
    from voicemod.effects import build_preset

    # 300 Hz: el phase vocoder deja este tono al mismo nivel con +4 y +5 (con 220 Hz el propio
    # shifter difiere ~6 dB entre ambos), así el test mide sólo el cambio de cadena.
    t = np.arange(SR) / SR
    sine = (0.5 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
    switcher = ChainSwitcher(build_preset("aguda", {"semitonos": 4}, SR, BLOCK), SR, BLOCK)
    blocks = [sine[i:i + BLOCK] for i in range(0, len(sine) - BLOCK + 1, BLOCK)]
    out = []
    for i, block in enumerate(blocks):
        if i == 80:
            switcher.request(build_preset("aguda", {"semitonos": 5}, SR, BLOCK))
        out.append(switcher.process(block).copy())
    signal = np.concatenate(out)
    win = 1024
    region = signal[40 * BLOCK:140 * BLOCK]
    rms = np.sqrt(np.mean(region[: len(region) // win * win].reshape(-1, win) ** 2, axis=1))
    ref = np.sqrt(np.mean(signal[40 * BLOCK:80 * BLOCK] ** 2))
    db = 20 * np.log10(rms / ref)
    assert db.min() > -2.0 and db.max() < 2.0, db.round(2)


class LatentConstStage(ConstStage):
    """Como ConstStage, pero entrega silencio durante sus primeras `latency` muestras."""

    def __init__(self, value: float, latency: int) -> None:
        super().__init__(value)
        self._latency = latency
        self._emitted = 0
        self._zeros = np.zeros(8192, dtype=np.float32)

    @property
    def latency_samples(self) -> int:
        return self._latency

    def reset(self) -> None:
        self._emitted = 0

    def process(self, block: np.ndarray) -> np.ndarray:
        n = len(block)
        out = self._zeros[:n].copy()
        silent = max(0, min(n, self._latency - self._emitted))
        out[silent:] = self._buf[: n - silent]
        self._emitted += n
        return out


def test_incoming_ramp_waits_for_the_new_chain_latency() -> None:
    latency = 768
    old, _ = _const_chain(0.5)
    switcher = ChainSwitcher(old, SR, BLOCK)
    switcher.request(EffectChain([LatentConstStage(-0.5, latency)]))
    out = _run(switcher, 16)
    assert np.allclose(out[:latency], 0.5)  # la vieja sigue entera mientras la nueva no suena
    assert out[latency + FADE // 2] < 0.5
    assert np.allclose(out[latency + FADE:], -0.5)


# --- R4-001: una cadena entrante que falla no congela el switcher ------------------------


class FailingStage(ConstStage):
    """Etapa que lanza en process() o en reset()."""

    def __init__(self, fail_process: bool = False, fail_reset: bool = False) -> None:
        super().__init__(0.9)
        self._fail_process = fail_process
        self._fail_reset = fail_reset

    def reset(self) -> None:
        if self._fail_reset:
            raise RuntimeError("reset roto")

    def process(self, block: np.ndarray) -> np.ndarray:
        if self._fail_process:
            raise RuntimeError("process roto")
        return super().process(block)


def test_failing_incoming_process_is_abandoned_and_later_requests_apply() -> None:
    old, _ = _const_chain(0.5)
    good, _ = _const_chain(-0.5)
    switcher = ChainSwitcher(old, SR, BLOCK)
    assert switcher.failed_switches == 0
    switcher.request(EffectChain([FailingStage(fail_process=True)]))
    out = _run(switcher, 4)
    assert np.allclose(out, 0.5)  # sigue sonando la cadena actual
    assert switcher.failed_switches == 1
    assert switcher.active_chain is old
    switcher.request(good)
    assert np.allclose(_run(switcher, 10)[-BLOCK:], -0.5)
    assert switcher.failed_switches == 1


def test_failing_reset_abandons_chain_but_next_request_is_consumed() -> None:
    old, _ = _const_chain(0.5)
    good, _ = _const_chain(-0.5)
    switcher = ChainSwitcher(old, SR, BLOCK)
    switcher.request(EffectChain([FailingStage(fail_reset=True)]))
    assert np.allclose(_run(switcher, 2), 0.5)
    assert switcher.failed_switches == 1
    switcher.request(good)
    assert np.allclose(_run(switcher, 10)[-BLOCK:], -0.5)


# --- bloque vacío (#15) -------------------------------------------------------------------


def test_empty_block_returns_empty_and_does_not_advance_fade_or_consume_request() -> None:
    from voicemod.effects import build_preset

    loud = np.random.default_rng(4).uniform(-0.9, 0.9, BLOCK).astype(np.float32)
    empty = np.zeros(0, dtype=np.float32)
    switchers = [ChainSwitcher(build_preset("femenina", {"aire": 100.0}, SR, BLOCK), SR, BLOCK) for _ in range(2)]
    for switcher in switchers:
        for _ in range(6):
            switcher.process(loud)
        switcher.request(build_preset("robot", None, SR, BLOCK))
    test, twin = switchers
    assert len(test.process(empty)) == 0  # con un pedido pendiente
    outs = []
    for switcher in switchers:
        outs.append(np.concatenate([switcher.process(loud).copy() for _ in range(2)]))
    assert len(test.process(empty)) == 0  # en mitad del fade
    outs[0] = np.concatenate([outs[0], *[test.process(loud).copy() for _ in range(8)]])
    outs[1] = np.concatenate([outs[1], *[twin.process(loud).copy() for _ in range(8)]])
    assert np.array_equal(outs[0], outs[1])
    test.set_bypass(True)
    for _ in range(10):
        test.process(loud)
    assert len(test.process(empty)) == 0  # cadena vacía (bypass)
