"""Efectos de voz y cadena de procesamiento.

Notas de diseño (medidas en la Fase 1, ver CLAUDE.md):
- `pedalboard.PitchShift` en modo streaming (`reset=False`) acumula ~51 700 muestras
  (~1,08 s a 48 kHz) antes de producir salida: inservible en tiempo real.
- Un desplazador por líneas de retardo con crossfade tiene poca latencia, pero reparte
  la energía en bandas laterales (440 Hz -> 420/487 Hz): suena "trémolo".
- Se usa un phase vocoder (algoritmo de S. M. Bernsee): frame de 1024 muestras con
  hop de 256 -> latencia de 768 muestras (16 ms a 48 kHz) y tono exacto.
pedalboard se reserva para los demás efectos (filtros, reverb, distorsión) en la Fase 2.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from typing import Protocol

import numpy as np

logger = logging.getLogger(__name__)

MAX_SEMITONES = 24.0


class Stage(Protocol):
    """Etapa de procesamiento mono en bloques: devuelve tantas muestras como recibe."""

    @property
    def latency_samples(self) -> int: ...

    def process(self, block: np.ndarray) -> np.ndarray: ...


class PitchShifter:
    """Cambio de tono en tiempo real con phase vocoder (STFT con solapamiento 4x).

    Por cada hop se analiza un frame con ventana Hann, se estima la frecuencia real de
    cada bin a partir de la diferencia de fase, se mueven los bins multiplicando su
    frecuencia por `ratio` y se resintetiza acumulando fase (overlap-add).

    Los buffers de estado, de E/S y todos los intermedios del análisis/síntesis están
    preasignados y se escriben con `out=`. Lo único que todavía reserva memoria por hop:
    - `np.fft.rfft` (espectro complejo de 513 bins) y `np.fft.irfft` (frame de 1024
      muestras), que no admiten `out=`, más su espacio de trabajo interno;
    - `np.add.at` puede usar un buffer interno chico para la suma con índices repetidos.
    """

    def __init__(
        self, semitones: float, sample_rate: int, max_block: int, frame_size: int = 1024, oversampling: int = 4
    ) -> None:
        if not -MAX_SEMITONES <= semitones <= MAX_SEMITONES:
            raise ValueError(
                f"semitonos fuera de rango ({semitones}); usa un valor entre "
                f"{-MAX_SEMITONES:g} y {MAX_SEMITONES:g}"
            )
        if max_block <= 0:
            raise ValueError("max_block debe ser positivo")
        self.semitones = float(semitones)
        self._ratio = 2.0 ** (self.semitones / 12.0)
        self._n = frame_size
        self._hop = frame_size // oversampling
        self._osamp = oversampling
        bins = frame_size // 2 + 1
        k = np.arange(bins, dtype=np.float64)
        self._k = k
        # Avance de fase esperado por hop para cada bin (precalculado: k * avance).
        expected = 2.0 * math.pi * self._hop / frame_size
        self._k_expected = k * expected
        self._window = (0.5 - 0.5 * np.cos(2.0 * math.pi * np.arange(frame_size) / frame_size)).astype(np.float64)
        # Hann² solapada 4x suma 1,5: se compensa en la síntesis (ventana y escala en un solo array).
        out_scale = 1.0 / float(np.sum(self._window**2) / self._hop)
        self._syn_window = self._window * out_scale
        # Factores constantes de fase <-> frecuencia en "unidades de bin".
        self._phase_to_bin = self._osamp / (2.0 * math.pi)
        self._bin_to_phase = 2.0 * math.pi / self._osamp
        # Mapeo fijo bin de análisis -> bin de síntesis para este ratio. Como ratio > 0,
        # round(k * ratio) no decrece: los bins válidos son un prefijo [:m] (slice, sin máscara).
        target = np.round(k * self._ratio).astype(np.int64)
        self._m = int(np.searchsorted(target, bins))
        self._target = target[: self._m].copy()

        # Estado del vocoder.
        self._frame = np.zeros(frame_size, dtype=np.float64)
        self._accum = np.zeros(frame_size, dtype=np.float64)
        self._last_phase = np.zeros(bins, dtype=np.float64)
        self._sum_phase = np.zeros(bins, dtype=np.float64)
        self._syn_mag = np.zeros(bins, dtype=np.float64)
        self._syn_freq = np.zeros(bins, dtype=np.float64)
        self._tmp = np.zeros(bins, dtype=np.float64)
        # Intermedios preasignados de cada hop.
        self._windowed = np.zeros(frame_size, dtype=np.float64)
        self._magnitude = np.zeros(bins, dtype=np.float64)
        self._phase = np.zeros(bins, dtype=np.float64)
        self._true_bin = np.zeros(bins, dtype=np.float64)
        self._syn_spectrum = np.zeros(bins, dtype=np.complex128)
        # Vistas (sin copia) de la parte real e imaginaria del espectro de síntesis.
        self._syn_re = self._syn_spectrum.real
        self._syn_im = self._syn_spectrum.imag

        # FIFOs de entrada/salida para tolerar bloques que no sean múltiplo del hop.
        self._in_fifo = np.zeros(self._hop + max_block, dtype=np.float64)
        self._in_len = 0
        self._prefill = 0 if max_block % self._hop == 0 else self._hop
        self._out_fifo = np.zeros(self._prefill + self._hop + 2 * max_block, dtype=np.float32)
        self._out_len = self._prefill
        self._out = np.zeros(max_block, dtype=np.float32)
        self._max_block = max_block

    @property
    def latency_samples(self) -> int:
        """Frame menos un hop (retardo del overlap-add) más el relleno inicial del FIFO."""
        return self._n - self._hop + self._prefill

    def process(self, block: np.ndarray) -> np.ndarray:
        """Procesa un bloque mono; devuelve una vista de un buffer interno (cópiala si la guardas)."""
        n = len(block)
        if n > self._max_block:
            raise ValueError(f"bloque de {n} muestras mayor que max_block={self._max_block}")
        hop = self._hop
        self._in_fifo[self._in_len:self._in_len + n] = block
        self._in_len += n
        consumed = 0
        while self._in_len - consumed >= hop:
            self._process_hop(self._in_fifo[consumed:consumed + hop])
            consumed += hop
        if consumed:
            remaining = self._in_len - consumed
            self._in_fifo[:remaining] = self._in_fifo[consumed:self._in_len]
            self._in_len = remaining

        out = self._out[:n]
        available = min(n, self._out_len)
        out[:available] = self._out_fifo[:available]
        out[available:] = 0.0  # no debería pasar: el prefill lo evita
        self._out_fifo[: self._out_len - available] = self._out_fifo[available:self._out_len]
        self._out_len -= available
        return out

    def _process_hop(self, new_samples: np.ndarray) -> None:
        n, hop = self._n, self._hop
        # Deslizar el frame de análisis e incorporar el hop nuevo.
        self._frame[:-hop] = self._frame[hop:]
        self._frame[-hop:] = new_samples

        # --- Análisis ---
        np.multiply(self._frame, self._window, out=self._windowed)
        spectrum = np.fft.rfft(self._windowed)  # reserva inevitable (rfft no admite out=)
        magnitude, phase = self._magnitude, self._phase
        np.abs(spectrum, out=magnitude)
        # np.angle no admite out=: arctan2(imag, real) es equivalente (vistas, sin copia).
        np.arctan2(spectrum.imag, spectrum.real, out=phase)
        delta = self._tmp
        np.subtract(phase, self._last_phase, out=delta)
        self._last_phase[:] = phase
        delta -= self._k_expected
        # Llevar la desviación de fase a [-π, π].
        delta += math.pi
        np.mod(delta, 2.0 * math.pi, out=delta)
        delta -= math.pi
        # Frecuencia real en "unidades de bin".
        true_bin = self._true_bin
        np.multiply(delta, self._phase_to_bin, out=true_bin)
        true_bin += self._k

        # --- Desplazamiento de tono ---
        m = self._m
        self._syn_mag.fill(0.0)
        self._syn_freq.fill(0.0)
        np.add.at(self._syn_mag, self._target, magnitude[:m])
        shifted = true_bin[:m]
        shifted *= self._ratio  # true_bin ya no se usa después: se escala en sitio
        self._syn_freq[self._target] = shifted

        # --- Síntesis ---
        delta = self._tmp
        np.subtract(self._syn_freq, self._k, out=delta)
        delta *= self._bin_to_phase
        delta += self._k_expected
        self._sum_phase += delta
        np.mod(self._sum_phase, 2.0 * math.pi, out=self._sum_phase)  # evita perder precisión
        # mag * e^(i·fase) = mag·cos + i·mag·sin, escrito directo en el buffer complejo.
        np.cos(self._sum_phase, out=self._syn_re)
        np.multiply(self._syn_re, self._syn_mag, out=self._syn_re)
        np.sin(self._sum_phase, out=self._syn_im)
        np.multiply(self._syn_im, self._syn_mag, out=self._syn_im)
        frame_out = np.fft.irfft(self._syn_spectrum, n)  # reserva inevitable (irfft no admite out=)
        frame_out *= self._syn_window
        self._accum += frame_out

        # El primer hop del acumulador ya está completo: pasa al FIFO de salida.
        end = self._out_len + hop
        np.clip(self._accum[:hop], -1.0, 1.0, out=self._out_fifo[self._out_len:end], casting="same_kind")
        self._out_len = end
        self._accum[:-hop] = self._accum[hop:]
        self._accum[-hop:] = 0.0


class EffectChain:
    """Secuencia de etapas mono. Sin etapas, devuelve el bloque tal cual (bypass)."""

    def __init__(self, stages: Sequence[Stage] = ()) -> None:
        self._stages = tuple(stages)

    @property
    def latency_samples(self) -> int:
        return sum(stage.latency_samples for stage in self._stages)

    def process(self, block: np.ndarray) -> np.ndarray:
        for stage in self._stages:
            block = stage.process(block)
        return block


def build_pitch_chain(semitones: float, sample_rate: int, max_block: int) -> EffectChain:
    """Cadena de la Fase 1: sólo cambio de tono (0 semitonos = voz original)."""
    if semitones == 0:
        return EffectChain()
    return EffectChain([PitchShifter(semitones, sample_rate, max_block)])
