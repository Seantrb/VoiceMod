"""Tests del preset "Voz femenina": tono y formantes independientes, brillo, aire, pasa-altos y reset."""

from __future__ import annotations

import numpy as np
import pytest

from voicemod.effects import PRESETS, BreathStage, EffectChain, PitchShifter, build_preset, resolve_params

SR = 48000
BLOCK = 256
F0 = 140.0
F0_UP = F0 * 2 ** (5 / 12)  # +5 semitonos
FORMANTS = ((700.0, 90.0, 1.0), (2000.0, 120.0, 0.5))  # (frecuencia, ancho de banda, ganancia)


def _vowel(seconds: float = 1.5, f0: float = F0) -> np.ndarray:
    """Vocal sintética: tren de pulsos a f0 filtrado por resonadores (respuesta impulsional sumada)."""
    n = int(SR * seconds)
    pulses = np.zeros(n)
    pulses[:: int(round(SR / f0))] = 1.0
    t = np.arange(int(0.05 * SR)) / SR
    ir = sum(g * np.exp(-np.pi * bw * t) * np.sin(2 * np.pi * f * t) for f, bw, g in FORMANTS)
    out = np.convolve(pulses, ir)[:n]
    return (0.4 * out / np.max(np.abs(out))).astype(np.float32)


def _sine(freq: float, seconds: float = 1.0, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _run(chain: EffectChain | PitchShifter | BreathStage, signal: np.ndarray, block: int = BLOCK) -> np.ndarray:
    out = np.zeros_like(signal)
    for i in range(0, len(signal), block):
        piece = signal[i:i + block]
        result = chain.process(piece)
        assert len(result) == len(piece)
        out[i:i + len(piece)] = result
    return out


def _avg_spectrum(signal: np.ndarray, frame: int = 8192) -> tuple[np.ndarray, np.ndarray]:
    """Espectro de potencia promedio (Welch) de la parte estable de la señal."""
    sig = signal[SR // 4:]
    win = np.hanning(frame)
    frames = [sig[i:i + frame] * win for i in range(0, len(sig) - frame, frame // 2)]
    power = np.mean([np.abs(np.fft.rfft(f)) ** 2 for f in frames], axis=0)
    return np.fft.rfftfreq(frame, 1 / SR), power


def _fundamental(signal: np.ndarray, expected: float) -> float:
    """Pico del fundamental cerca de `expected` (±12 %), refinado con interpolación parabólica.

    Se busca cerca del valor esperado porque la envolvente puede hacer que el 2.º armónico sea más
    fuerte que el fundamental; un desvío mayor al 12 % falla igual en las aserciones (approx 3 %).
    """
    freqs, power = _avg_spectrum(signal)
    band = (freqs > expected * 0.88) & (freqs < expected * 1.12)
    idx = int(np.flatnonzero(band)[np.argmax(power[band])])
    a, b, c = np.log(power[idx - 1:idx + 2] + 1e-20)
    offset = 0.5 * (a - c) / (a - 2 * b + c)
    return float((idx + offset) * (freqs[1] - freqs[0]))


def _envelope_peaks(signal: np.ndarray, expected_f0: float) -> tuple[float, float]:
    """Picos de la envolvente (F1, F2) a partir de la amplitud de cada armónico.

    En cada región se toma el armónico más fuerte y se refina con una parábola en dB sobre él y sus
    dos vecinos (la envolvente de una resonancia es suave), así la medida no queda cuantizada a f0.
    """
    f0 = _fundamental(signal, expected_f0)
    freqs, power = _avg_spectrum(signal)
    df = freqs[1] - freqs[0]
    harmonics = np.arange(f0, 4000, f0)
    amps = np.array([power[max(int(round(h / df)) - 3, 0):int(round(h / df)) + 4].max() for h in harmonics])
    env_db = 10 * np.log10(amps + 1e-20)
    peaks = []
    for lo, hi in ((450.0, 1150.0), (1500.0, 3000.0)):
        idx = np.flatnonzero((harmonics >= lo) & (harmonics <= hi))
        i = int(idx[np.argmax(env_db[idx])])
        a, b, c = env_db[i - 1:i + 2]
        offset = float(np.clip(0.5 * (a - c) / (a - 2 * b + c), -1.0, 1.0))
        peaks.append(float(harmonics[i] + offset * f0))
    return peaks[0], peaks[1]


# --- independencia tono / formantes --------------------------------------------------


def test_input_vowel_has_expected_envelope_peaks() -> None:
    p1, p2 = _envelope_peaks(_vowel(), F0)
    assert p1 == pytest.approx(700, rel=0.1)
    assert p2 == pytest.approx(2000, rel=0.1)


def test_tono_raises_fundamental_and_formantes_zero_keeps_envelope() -> None:
    vowel = _vowel()
    p1, p2 = _envelope_peaks(vowel, F0)
    out = _run(build_preset("femenina", {"tono": 5, "formantes": 0, "brillo": 0}, SR, BLOCK), vowel)
    assert _fundamental(out, F0_UP) == pytest.approx(F0_UP, rel=0.03)
    q1, q2 = _envelope_peaks(out, F0_UP)
    assert q1 / p1 == pytest.approx(1.0, abs=0.1)
    assert q2 / p2 == pytest.approx(1.0, abs=0.1)


def test_formantes_shift_envelope_up_by_percentage() -> None:
    vowel = _vowel()
    p1, p2 = _envelope_peaks(vowel, F0)
    out = _run(build_preset("femenina", {"tono": 5, "formantes": 20, "brillo": 0}, SR, BLOCK), vowel)
    assert _fundamental(out, F0_UP) == pytest.approx(F0_UP, rel=0.03)
    q1, q2 = _envelope_peaks(out, F0_UP)
    assert q1 / p1 == pytest.approx(1.2, abs=0.1)
    assert q2 / p2 == pytest.approx(1.2, abs=0.1)


def test_plain_pitch_shift_moves_envelope_with_pitch_for_contrast() -> None:
    # Sin preservación (preset "aguda"), la envolvente sube con el tono: confirma que la medida discrimina.
    vowel = _vowel()
    p1, p2 = _envelope_peaks(vowel, F0)
    q1, q2 = _envelope_peaks(_run(build_preset("aguda", {"semitonos": 5}, SR, BLOCK), vowel), F0_UP)
    assert q1 / p1 == pytest.approx(2 ** (5 / 12), abs=0.12)
    assert q2 / p2 == pytest.approx(2 ** (5 / 12), abs=0.12)


def test_formant_shift_without_pitch_keeps_fundamental() -> None:
    vowel = _vowel()
    p1, _ = _envelope_peaks(vowel, F0)
    shifter = PitchShifter(0, SR, BLOCK, formant_ratio=1.2)
    out = _run(shifter, vowel)
    assert _fundamental(out, F0) == pytest.approx(F0, rel=0.03)
    q1, _ = _envelope_peaks(out, F0)
    assert q1 / p1 == pytest.approx(1.2, abs=0.1)


def test_pitch_shifter_rejects_invalid_formant_ratio() -> None:
    for bad in (0.0, -1.0, float("nan"), 3.0):
        with pytest.raises(ValueError, match="formant_ratio"):
            PitchShifter(5, SR, BLOCK, formant_ratio=bad)


# --- cadena: brillo, pasa-altos, límites y reset ------------------------------------


def _band_energy(signal: np.ndarray, lo: float, hi: float) -> float:
    freqs, power = _avg_spectrum(signal)
    return float(power[(freqs >= lo) & (freqs <= hi)].sum())


def test_brillo_raises_presence_band() -> None:
    noise = np.random.default_rng(3).uniform(-0.2, 0.2, SR).astype(np.float32)
    dull = _run(build_preset("femenina", {"brillo": 0}, SR, BLOCK), noise)
    bright = _run(build_preset("femenina", {"brillo": 100}, SR, BLOCK), noise)
    gain_db = 10 * np.log10(_band_energy(bright, 3000, 6000) / _band_energy(dull, 3000, 6000))
    assert 2.0 < gain_db < 8.0
    # Fuera de la banda de presencia casi no cambia.
    low_db = 10 * np.log10(_band_energy(bright, 500, 1000) / _band_energy(dull, 500, 1000))
    assert abs(low_db) < 1.5


def _level_db(signal: np.ndarray, freq: float) -> float:
    freqs, power = _avg_spectrum(signal)
    idx = int(round(freq / freqs[1]))
    return float(10 * np.log10(power[idx - 3:idx + 4].max()))


def test_highpass_attenuates_60_hz_hum() -> None:
    # Vocal + zumbido de 60 Hz: el zumbido (que sale a 60 Hz * 2^(5/12)) baja >10 dB respecto de
    # los armónicos de la zona de F1. (Con senos puros solos no sirve: la preservación de formantes
    # impone la envolvente de un único pico y el nivel depende del desplazamiento.)
    noisy = _vowel() + _sine(60, 1.5, 0.1)
    out = _run(build_preset("femenina", {"tono": 5, "formantes": 0, "brillo": 0}, SR, BLOCK), noisy)
    hum_in = _level_db(noisy, 60) - max(_level_db(noisy, 4 * F0), _level_db(noisy, 5 * F0))
    hum_out = _level_db(out, 60 * 2 ** (5 / 12)) - max(_level_db(out, 3 * F0_UP), _level_db(out, 4 * F0_UP))
    assert hum_out - hum_in < -10


def test_soft_cut_between_200_and_400_hz_is_gentle() -> None:
    # Con tono y formantes medidos sobre ruido: la banda 250-350 Hz baja unos pocos dB, no desaparece.
    noise = np.random.default_rng(4).uniform(-0.2, 0.2, SR).astype(np.float32)
    out = _run(build_preset("femenina", {"tono": 3, "formantes": 0, "brillo": 0}, SR, BLOCK), noise)
    ratio_db = 10 * np.log10((_band_energy(out, 250, 350) / 100) / (_band_energy(out, 800, 1200) / 400))
    assert -8.0 < ratio_db < -1.0


@pytest.mark.parametrize("block", [BLOCK, 100])
@pytest.mark.parametrize("params", [None, {"tono": 8, "formantes": 25, "brillo": 100, "aire": 100},
                                    {"tono": 3, "formantes": 0, "aire": 0}])
def test_output_finite_bounded_and_constant_length(block: int, params: dict[str, float] | None) -> None:
    chain = build_preset("femenina", params, SR, BLOCK)
    loud = np.random.default_rng(1).uniform(-1, 1, SR // 2).astype(np.float32)
    out = _run(chain, loud, block)
    assert np.all(np.isfinite(out))
    assert np.max(np.abs(out)) <= 1.0
    silence = _run(chain, np.zeros(SR // 4, dtype=np.float32), block)
    assert np.all(np.isfinite(silence))


def test_latency_is_the_vocoder_latency_and_truthful() -> None:
    chain = build_preset("femenina", None, SR, BLOCK)
    assert chain.latency_samples == PitchShifter(5, SR, BLOCK).latency_samples == 768
    # Nada sale antes de la latencia declarada menos el frame (ventana Hann): la salida no se adelanta.
    click = np.zeros(SR // 2, dtype=np.float32)
    click[SR // 8:SR // 8 + 2000] = np.random.default_rng(2).uniform(-0.5, 0.5, 2000)
    # Se descuenta la compensación de nivel fija del preset (umbral referido al nivel sin ganancia).
    out = _run(chain, click) / 10 ** (PRESETS["femenina"].makeup_db / 20)
    onset = int(np.flatnonzero(np.abs(out) > 1e-3)[0]) - SR // 8
    assert 0 <= onset <= chain.latency_samples
    _run(chain, np.zeros(SR // 4, dtype=np.float32))
    assert chain.latency_samples == 768  # los filtros no agregan relleno en streaming


def test_reset_clears_state() -> None:
    vowel = _vowel(0.5)
    fresh = _run(build_preset("femenina", None, SR, BLOCK), vowel)
    chain = build_preset("femenina", None, SR, BLOCK)
    _run(chain, np.random.default_rng(6).uniform(-0.5, 0.5, SR // 2).astype(np.float32))
    chain.reset()
    silence = _run(chain, np.zeros(SR // 8, dtype=np.float32))
    assert np.max(np.abs(silence)) < 1e-6  # sin cola vieja
    chain.reset()
    assert np.allclose(_run(chain, vowel), fresh, atol=1e-5)


# --- aire (S18): respiración suave en agudos que sigue a la voz ----------------------


def test_aire_zero_equals_chain_without_breath_stage() -> None:
    params = resolve_params("femenina", {"aire": 0})
    without = EffectChain([st for st in PRESETS["femenina"].build(params, SR, BLOCK)
                           if not isinstance(st, BreathStage)], max_block=BLOCK,
                          makeup_db=PRESETS["femenina"].makeup_db)
    vowel = _vowel(0.5)
    assert np.array_equal(_run(build_preset("femenina", params, SR, BLOCK), vowel), _run(without, vowel))


def test_aire_raises_2_8_khz_energy_and_keeps_pitch_and_formants() -> None:
    vowel = _vowel()
    dry = _run(build_preset("femenina", {"aire": 0}, SR, BLOCK), vowel)
    airy = _run(build_preset("femenina", {"aire": 100}, SR, BLOCK), vowel)
    # El ruido va a 2-8 kHz, pero la vocal de prueba tiene F2 en 2 kHz (2-3 kHz es ~-6,5 dB del total
    # de la voz): el aumento se mide en 3-8 kHz, donde la respiración es lo que se oye.
    assert _band_energy(airy, 2000, 8000) > _band_energy(dry, 2000, 8000)
    gain_db = 10 * np.log10(_band_energy(airy, 3000, 8000) / _band_energy(dry, 3000, 8000))
    assert gain_db > 3.0
    # La respiración queda muy por debajo de la voz (energía total del ruido agregado).
    added_db = 10 * np.log10(np.sum((airy - dry) ** 2) / np.sum(dry**2))
    assert -24.0 < added_db < -10.0
    assert _fundamental(airy, F0_UP) == pytest.approx(_fundamental(dry, F0_UP), rel=0.01)
    d1, d2 = _envelope_peaks(dry, F0_UP)
    a1, a2 = _envelope_peaks(airy, F0_UP)
    assert a1 / d1 == pytest.approx(1.0, abs=0.05)
    assert a2 / d2 == pytest.approx(1.0, abs=0.05)


@pytest.mark.parametrize("block", [BLOCK, 100])
def test_aire_silence_in_silence_out(block: int) -> None:
    chain = build_preset("femenina", {"aire": 100}, SR, BLOCK)
    assert np.max(np.abs(_run(chain, np.zeros(SR // 2, dtype=np.float32), block))) < 1e-4
    # Tras hablar, el silencio vuelve a ser silencio (la compuerta cierra, sin siseo constante).
    _run(chain, _vowel(0.5), block)
    tail = _run(chain, np.zeros(SR // 2, dtype=np.float32), block)
    assert np.max(np.abs(tail[SR // 4:])) < 1e-4


def test_breath_follows_voice_envelope() -> None:
    def added_rms(amp: float) -> float:
        stage = BreathStage(1.0, SR, BLOCK)
        voice = _vowel(0.5) * amp
        return float(np.sqrt(np.mean((_run(stage, voice) - voice)[SR // 8:] ** 2)))

    loud, quiet = added_rms(1.0), added_rms(0.25)
    assert quiet > 0
    assert loud / quiet == pytest.approx(4.0, rel=0.25)


def test_breath_stage_zero_amount_is_identity_and_has_no_latency() -> None:
    stage = BreathStage(0.0, SR, BLOCK)
    vowel = _vowel(0.2)
    assert np.array_equal(_run(stage, vowel), vowel)
    assert BreathStage(1.0, SR, BLOCK).latency_samples == 0


def test_breath_stage_rejects_invalid_amount() -> None:
    for bad in (-0.1, 1.1, float("nan")):
        with pytest.raises(ValueError, match="amount"):
            BreathStage(bad, SR, BLOCK)


def test_breath_stage_reset_restores_fresh_behaviour() -> None:
    vowel = _vowel(0.5)
    fresh = _run(BreathStage(1.0, SR, BLOCK), vowel)
    stage = BreathStage(1.0, SR, BLOCK)
    _run(stage, _vowel(0.3))
    stage.reset()
    assert np.array_equal(_run(stage, vowel), fresh)
