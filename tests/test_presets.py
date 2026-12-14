"""Tests de los presets de la Fase 2 (registro, validación y comportamiento audible)."""

from __future__ import annotations

import re

import numpy as np
import pytest

from voicemod.effects import PRESETS, EffectChain, PedalboardStage, build_preset

SR = 48000
BLOCK = 256

EXPECTED_PRESETS = [
    ("grave", "Grave"),
    ("aguda", "Aguda"),
    ("robot", "Robot"),
    ("radio", "Radio/Teléfono"),
    ("eco", "Eco/Cueva"),
    ("demonio", "Demonio"),
    ("ardilla", "Ardilla"),
    ("femenina", "Voz femenina"),
]

# S17/S18: "Voz femenina" tiene cuatro parámetros (tono, formantes, brillo, aire); los presets de la
# Fase 2 tienen 1-2 (S13).
MAX_PARAMS = {"femenina": 4}


def _sine(freq: float, seconds: float = 1.0, amp: float = 0.5) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _run(chain: EffectChain, signal: np.ndarray, block: int = BLOCK) -> np.ndarray:
    out = np.zeros_like(signal)
    for i in range(0, len(signal), block):
        piece = signal[i:i + block]
        result = chain.process(piece)
        assert len(result) == len(piece)
        out[i:i + len(piece)] = result
    return out


def _spectrum(signal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mag = np.abs(np.fft.rfft(signal * np.hanning(len(signal))))
    return np.fft.rfftfreq(len(signal), 1 / SR), mag


def _dominant_freq(signal: np.ndarray) -> float:
    freqs, mag = _spectrum(signal)
    return float(freqs[np.argmax(mag)])


def _level_at(signal: np.ndarray, freq: float) -> float:
    freqs, mag = _spectrum(signal)
    idx = int(np.argmin(np.abs(freqs - freq)))
    return float(mag[max(idx - 2, 0):idx + 3].max())


# --- registro ------------------------------------------------------------------------


def test_registry_has_the_eight_presets_in_order() -> None:
    assert [(slug, spec.label) for slug, spec in PRESETS.items()] == EXPECTED_PRESETS
    for spec in PRESETS.values():
        assert 1 <= len(spec.params) <= MAX_PARAMS.get(spec.slug, 2)
        for p in spec.params:
            assert p.minimum <= p.default <= p.maximum
            assert p.step > 0


@pytest.mark.parametrize("slug", [s for s, _ in EXPECTED_PRESETS])
@pytest.mark.parametrize("block", [BLOCK, 100])
def test_every_preset_builds_with_defaults_and_stays_bounded(slug: str, block: int) -> None:
    chain = build_preset(slug, None, SR, BLOCK)
    noise = np.random.default_rng(1).uniform(-1, 1, SR // 2).astype(np.float32)
    out = _run(chain, noise, block)
    assert np.all(np.isfinite(out))
    assert np.max(np.abs(out)) <= 1.0
    assert chain.latency_samples >= 0


def _param_cases() -> list[tuple[str, str, float, float]]:
    return [(slug, p.name, p.minimum, p.maximum) for slug, spec in PRESETS.items() for p in spec.params]


@pytest.mark.parametrize(("slug", "name", "minimum", "maximum"), _param_cases())
def test_param_boundaries_accepted_and_out_of_range_rejected(
    slug: str, name: str, minimum: float, maximum: float
) -> None:
    build_preset(slug, {name: minimum}, SR, BLOCK)
    build_preset(slug, {name: maximum}, SR, BLOCK)
    expected = re.escape(f"'{name}'") + ".*" + re.escape(f"entre {minimum:g} y {maximum:g}")
    for bad in (minimum - 0.01, maximum + 0.01, float("nan")):
        with pytest.raises(ValueError, match=expected):
            build_preset(slug, {name: bad}, SR, BLOCK)


def test_unknown_slug_is_rejected_listing_options() -> None:
    with pytest.raises(ValueError, match=r"Preset desconocido 'gato'.*grave.*ardilla, femenina"):
        build_preset("gato", None, SR, BLOCK)


def test_unknown_param_is_rejected_listing_valid_ones() -> None:
    with pytest.raises(ValueError, match=r"desconocido 'volumen'.*frecuencia, intensidad"):
        build_preset("robot", {"volumen": 1.0}, SR, BLOCK)


def test_femenina_params_ranges_and_defaults() -> None:
    spec = PRESETS["femenina"]
    assert [(p.name, p.minimum, p.maximum, p.default) for p in spec.params] == [
        ("tono", 3, 8, 5), ("formantes", 0, 25, 15), ("brillo", 0, 100, 50), ("aire", 0, 100, 20)]
    assert [p.unit for p in spec.params] == ["st", "%", "", ""]


def test_femenina_out_of_range_message_names_param_and_range() -> None:
    with pytest.raises(ValueError, match=r"El parámetro 'formantes' del preset 'Voz femenina' debe estar entre 0 y 25"):
        build_preset("femenina", {"formantes": 30}, SR, BLOCK)
    with pytest.raises(ValueError, match=r"El parámetro 'aire' del preset 'Voz femenina' debe estar entre 0 y 100"):
        build_preset("femenina", {"aire": 101}, SR, BLOCK)
    with pytest.raises(ValueError, match=r"desconocido 'semitonos'.*tono, formantes, brillo, aire"):
        build_preset("femenina", {"semitonos": 5}, SR, BLOCK)


def test_messages_are_cp1252_encodable() -> None:
    for call in (lambda: build_preset("gato", None, SR, BLOCK),
                 lambda: build_preset("robot", {"volumen": 1}, SR, BLOCK),
                 lambda: build_preset("grave", {"semitonos": 3}, SR, BLOCK)):
        with pytest.raises(ValueError) as info:
            call()
        str(info.value).encode("cp1252")
    for spec in PRESETS.values():
        spec.label.encode("cp1252")
        for p in spec.params:
            (p.label + p.unit).encode("cp1252")


# --- comportamiento audible ---------------------------------------------------------


def test_grave_lowers_and_aguda_ardilla_raise_pitch() -> None:
    sine = _sine(220)
    grave = _dominant_freq(_run(build_preset("grave", None, SR, BLOCK), sine)[SR // 4:])
    aguda = _dominant_freq(_run(build_preset("aguda", None, SR, BLOCK), sine)[SR // 4:])
    ardilla = _dominant_freq(_run(build_preset("ardilla", None, SR, BLOCK), sine)[SR // 4:])
    demonio = _dominant_freq(_run(build_preset("demonio", None, SR, BLOCK), sine)[SR // 4:])
    assert grave == pytest.approx(220 * 2 ** (-5 / 12), rel=0.03)
    assert aguda == pytest.approx(220 * 2 ** (4 / 12), rel=0.03)
    assert ardilla == pytest.approx(220 * 2 ** (9 / 12), rel=0.03)
    assert demonio == pytest.approx(220 * 2 ** (-7 / 12), rel=0.03)


def test_robot_ring_modulates_into_sidebands() -> None:
    out = _run(build_preset("robot", {"frecuencia": 80, "intensidad": 1}, SR, BLOCK), _sine(440))
    tail = out[SR // 4:]
    low, high, original = _level_at(tail, 360), _level_at(tail, 520), _level_at(tail, 440)
    freqs, mag = _spectrum(tail)
    top_two = sorted(float(f) for f in freqs[np.argsort(mag)[-2:]])
    assert top_two[0] == pytest.approx(360, abs=3)
    assert top_two[1] == pytest.approx(520, abs=3)
    assert original < 0.05 * min(low, high)


def test_robot_intensity_zero_is_dry() -> None:
    sine = _sine(440, 0.1)
    out = _run(build_preset("robot", {"intensidad": 0}, SR, BLOCK), sine)
    assert np.allclose(out, sine, atol=1e-6)


def test_radio_band_limits_voice() -> None:
    chain_levels = {}
    for freq in (100, 1000, 8000):
        chain = build_preset("radio", None, SR, BLOCK)
        chain_levels[freq] = _level_at(_run(chain, _sine(freq, amp=0.3))[SR // 4:], freq)
    ref = chain_levels[1000]
    assert 20 * np.log10(chain_levels[100] / ref) < -10
    assert 20 * np.log10(chain_levels[8000] / ref) < -10


def test_eco_leaves_a_tail_after_input_stops() -> None:
    signal = np.concatenate([_sine(300, 0.5), np.zeros(SR // 2, dtype=np.float32)])
    out = _run(build_preset("eco", None, SR, BLOCK), signal)
    tail = out[SR // 2 + int(0.05 * SR):SR // 2 + int(0.4 * SR)]
    assert np.sqrt(np.mean(tail**2)) > 0.01


# --- PedalboardStage ---------------------------------------------------------------


class ShortFirstBoard:
    """Board falso que en el primer bloque entrega `delay` muestras de menos (como un plugin con latencia)."""

    def __init__(self, delay: int) -> None:
        self._delay = delay
        self._held = np.zeros(0, dtype=np.float32)
        self.calls = 0

    def __call__(self, block: np.ndarray, sample_rate: float, reset: bool = True) -> np.ndarray:
        assert reset is False
        self.calls += 1
        data = np.concatenate([self._held, block])
        if self.calls == 1:
            self._held = data[len(data) - self._delay:].copy()
            return data[: len(data) - self._delay].copy()
        self._held = data[len(block):].copy()
        return data[: len(block)].copy()


def test_pedalboard_stage_keeps_block_length_and_reports_latency() -> None:
    delay = 64
    stage = PedalboardStage(ShortFirstBoard(delay), SR, BLOCK)
    signal = np.random.default_rng(2).uniform(-0.5, 0.5, BLOCK * 8).astype(np.float32)
    out = np.zeros_like(signal)
    for i in range(0, len(signal), BLOCK):
        result = stage.process(signal[i:i + BLOCK])
        assert len(result) == BLOCK
        out[i:i + BLOCK] = result
    assert stage.latency_samples == delay
    assert np.allclose(out[:delay], 0.0)
    assert np.allclose(out[delay:], signal[:-delay])


def test_pedalboard_stage_with_real_plugin_keeps_length() -> None:
    import pedalboard

    stage = PedalboardStage(pedalboard.Pedalboard([pedalboard.LowpassFilter(3000)]), SR, BLOCK)
    for n in (BLOCK, 100, 1):
        assert len(stage.process(np.zeros(n, dtype=np.float32))) == n


class ResettableShortFirstBoard(ShortFirstBoard):
    """Igual que ShortFirstBoard, pero `reset()` vuelve a entregar menos muestras en el primer bloque."""

    def reset(self) -> None:
        self._held = np.zeros(0, dtype=np.float32)
        self.calls = 0


def test_pedalboard_stage_reset_keeps_known_latency() -> None:
    delay = 64
    stage = PedalboardStage(ResettableShortFirstBoard(delay), SR, BLOCK)
    rng = np.random.default_rng(5)
    for _ in range(4):
        stage.process(rng.uniform(-0.5, 0.5, BLOCK).astype(np.float32))
    measured = stage.latency_samples
    assert measured == delay
    stage.reset()
    assert stage.latency_samples == measured  # lo lee ChainSwitcher justo después del reset
    signal = rng.uniform(-0.5, 0.5, BLOCK * 6).astype(np.float32)
    out = np.concatenate([stage.process(signal[i:i + BLOCK]).copy() for i in range(0, len(signal), BLOCK)])
    assert stage.latency_samples == measured  # no se acumula latencia extra tras el reset
    assert np.allclose(out[:delay], 0.0)
    assert np.allclose(out[delay:], signal[:-delay])


# --- bloque vacío (#15) -------------------------------------------------------------------


@pytest.mark.parametrize("slug", [s for s, _ in EXPECTED_PRESETS])
def test_empty_block_after_loud_input_returns_empty_without_state_change(slug: str) -> None:
    params = {"aire": 100.0} if slug == "femenina" else None  # compuerta del aire bien abierta
    loud = np.random.default_rng(3).uniform(-0.9, 0.9, BLOCK * 8).astype(np.float32)
    probe = _sine(300, 0.1)
    chain = build_preset(slug, params, SR, BLOCK)
    twin = build_preset(slug, params, SR, BLOCK)
    _run(chain, loud)
    _run(twin, loud)
    empty = chain.process(np.zeros(0, dtype=np.float32))
    assert len(empty) == 0
    # El bloque vacío no cambia el estado: la cadena sigue igual que su gemela.
    assert np.array_equal(_run(chain, probe), _run(twin, probe))


# --- nivel de salida de los presets de tono/formantes (#4/#5) -----------------------------


def _speech() -> np.ndarray:
    """Señal tipo voz: vocales (tren de pulsos a 110/140/180 Hz por resonadores de formantes) con
    envolvente silábica de 4 Hz, cada una seguida de una ráfaga de ruido rosado (fricativa)."""
    rng = np.random.default_rng(7)
    vowels = (((700, 90, 1.0), (1200, 110, 0.6), (2600, 160, 0.3)),
              ((300, 60, 1.0), (2300, 120, 0.5), (3000, 180, 0.3)),
              ((500, 80, 1.0), (900, 100, 0.7), (2500, 150, 0.3)))
    t = np.arange(int(0.05 * SR)) / SR
    parts = []
    for f0, formants in zip((110.0, 140.0, 180.0), vowels):
        pulses = np.zeros(SR)
        pulses[:: int(round(SR / f0))] = 1.0
        ir = sum(g * np.exp(-np.pi * bw * t) * np.sin(2 * np.pi * f * t) for f, bw, g in formants)
        vowel = np.convolve(pulses, ir)[:SR]
        vowel *= 0.15 / np.sqrt(np.mean(vowel**2))
        parts.append(vowel * (0.55 - 0.45 * np.cos(2 * np.pi * 4 * np.arange(SR) / SR)))
        white = rng.standard_normal(int(0.15 * SR))
        spec = np.fft.rfft(white)
        freqs = np.fft.rfftfreq(len(white), 1 / SR)
        spec[0] = 0.0
        spec[1:] /= np.sqrt(freqs[1:])
        pink = np.fft.irfft(spec, len(white))
        parts.append(pink * 0.05 / np.sqrt(np.mean(pink**2)))
    return np.concatenate(parts).astype(np.float32)


def _level_change_db(slug: str, params: dict[str, float] | None = None) -> float:
    """RMS de largo plazo de la salida respecto de la entrada (alineadas por la latencia), en dB."""
    speech = _speech()
    chain = build_preset(slug, params, SR, BLOCK)
    out = _run(chain, speech)
    lat = chain.latency_samples
    rms_out = np.sqrt(np.mean(out[lat:].astype(np.float64) ** 2))
    rms_in = np.sqrt(np.mean(speech[: len(speech) - lat].astype(np.float64) ** 2))
    return float(20 * np.log10(rms_out / rms_in))


@pytest.mark.parametrize(
    ("slug", "params"),
    [("grave", None), ("aguda", None), ("demonio", None), ("ardilla", None), ("femenina", None),
     ("femenina", {"aire": 0.0})],
)
def test_pitch_presets_keep_speech_level_within_1_5_db(slug: str, params: dict[str, float] | None) -> None:
    assert abs(_level_change_db(slug, params)) <= 1.5


@pytest.mark.parametrize("slug", ["aguda", "ardilla", "femenina"])
def test_makeup_gain_soft_limits_loud_peaks_instead_of_hard_clipping(slug: str) -> None:
    """Con ganancia de compensación > 0 dB, los picos fuertes se limitan suavemente (sin aplanarse en ±1)."""
    chain = build_preset(slug, None, 48000, 256)
    t = np.arange(48000) / 48000
    loud = (0.9 * np.sin(2 * np.pi * 180 * t)).astype(np.float32)
    out = np.concatenate([chain.process(loud[i:i + 256]).copy() for i in range(0, len(loud), 256)])
    assert np.all(np.isfinite(out))
    assert np.max(np.abs(out)) < 1.0
    assert np.count_nonzero(np.abs(out) >= 0.999) == 0
