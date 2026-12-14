"""Tests del pitch shifter de baja latencia y de la cadena de efectos."""

import numpy as np
import pytest

from voicemod.effects import EffectChain, PitchShifter, build_pitch_chain

SR = 48000
BLOCK = 256


def _dominant_freq(signal: np.ndarray, sr: int) -> float:
    windowed = signal * np.hanning(len(signal))
    spectrum = np.abs(np.fft.rfft(windowed))
    return float(np.fft.rfftfreq(len(signal), 1 / sr)[np.argmax(spectrum)])


def _run(chain: EffectChain, signal: np.ndarray) -> np.ndarray:
    out = np.zeros_like(signal)
    for i in range(0, len(signal), BLOCK):
        out[i:i + BLOCK] = chain.process(signal[i:i + BLOCK])
    return out


@pytest.mark.parametrize(("semitones", "expected"), [(12, 440.0), (-12, 110.0), (5, 220 * 2 ** (5 / 12))])
def test_pitch_shifter_moves_dominant_frequency(semitones: float, expected: float) -> None:
    t = np.arange(SR) / SR
    sine = (0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    out = _run(build_pitch_chain(semitones, SR, BLOCK), sine)
    measured = _dominant_freq(out[SR // 4:], SR)
    assert measured == pytest.approx(expected, rel=0.03)


def test_pitch_chain_zero_semitones_is_passthrough() -> None:
    chain = build_pitch_chain(0, SR, BLOCK)
    block = np.linspace(-1, 1, BLOCK, dtype=np.float32)
    assert np.array_equal(chain.process(block), block)
    assert chain.latency_samples == 0


def test_pitch_shifter_latency_is_below_target() -> None:
    shifter = PitchShifter(semitones=7, sample_rate=SR, max_block=BLOCK)
    assert 0 < shifter.latency_samples / SR * 1000 < 30


def test_pitch_shifter_rejects_out_of_range_semitones() -> None:
    with pytest.raises(ValueError, match="semitonos"):
        PitchShifter(semitones=25, sample_rate=SR, max_block=BLOCK)


def test_pitch_shifter_output_stays_bounded() -> None:
    noise = np.random.default_rng(0).uniform(-1, 1, SR).astype(np.float32)
    out = _run(build_pitch_chain(-7, SR, BLOCK), noise)
    assert np.all(np.isfinite(out))
    assert np.max(np.abs(out)) <= 1.0001
