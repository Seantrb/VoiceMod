"""Efectos de voz y cadena de procesamiento.

Notas de diseño (medidas en la Fase 1, ver CLAUDE.md):
- `pedalboard.PitchShift` en modo streaming (`reset=False`) acumula ~51 700 muestras
  (~1,08 s a 48 kHz) antes de producir salida: inservible en tiempo real.
- Un desplazador por líneas de retardo con crossfade tiene poca latencia, pero reparte
  la energía en bandas laterales (440 Hz -> 420/487 Hz): suena "trémolo".
- Se usa un phase vocoder (algoritmo de S. M. Bernsee): frame de 1024 muestras con
  hop de 256 -> latencia de 768 muestras (16 ms a 48 kHz) y tono exacto.
pedalboard se usa para los demás efectos (filtros, reverb, distorsión, delay) de los presets
de la Fase 2, envuelto en `PedalboardStage` para garantizar bloques de largo constante.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

logger = logging.getLogger(__name__)

MAX_SEMITONES = 24.0
# Rango admitido para el factor de formantes (1.0 = preservar la envolvente de la voz original).
MIN_FORMANT_RATIO = 0.5
MAX_FORMANT_RATIO = 2.0
# Corte del lifter cepstral en segundos de "quefrencia" (144 coeficientes a 48 kHz): debe quedar por
# debajo del periodo de la voz de entrada (F0 < ~330 Hz; una voz masculina va de ~85 a ~180 Hz) para
# que la ondulación de los armónicos quede fuera de la envolvente. Medido con una vocal sintética:
# con 1,4 ms la envolvente es tan lisa que el pico de F1 sigue al tono; con 3 ms F1/F2 quedan
# dentro de ±5 % al preservar y a ~+20 % con formant_ratio=1.2.
LIFTER_SECONDS = 0.003


class Stage(Protocol):
    """Etapa de procesamiento mono en bloques: devuelve tantas muestras como recibe."""

    @property
    def latency_samples(self) -> int: ...

    def process(self, block: np.ndarray) -> np.ndarray: ...

    # Opcional: `reset()` borra el estado interno (colas, fases). Lo llama el hilo de audio.


class PitchShifter:
    """Cambio de tono en tiempo real con phase vocoder (STFT con solapamiento 4x).

    Por cada hop se analiza un frame con ventana Hann, se estima la frecuencia real de
    cada bin a partir de la diferencia de fase, se mueven los bins multiplicando su
    frecuencia por `ratio` y se resintetiza acumulando fase (overlap-add).

    Formantes (`formant_ratio`): con `None` (por defecto) la envolvente espectral se mueve junto
    con el tono (voz "ardilla"). Con un número, el tono y los formantes quedan independientes:
    por hop se estima la envolvente con un lifter cepstral (log|X| -> cepstro -> se conservan
    sólo los coeficientes de baja quefrencia -> exp), se "blanquea" el espectro dividiéndolo por
    ella, se desplaza esa estructura fina (armónicos) por `ratio` y se vuelve a multiplicar por la
    envolvente estirada `formant_ratio` veces (1.0 = formantes preservados; 1.2 = 20 % más arriba).
    No agrega latencia (mismo frame y hop).

    Los buffers de estado, de E/S y todos los intermedios del análisis/síntesis están
    preasignados y se escriben con `out=`. Lo único que todavía reserva memoria por hop:
    - `np.fft.rfft` (espectro complejo de 513 bins) y `np.fft.irfft` (frame de 1024
      muestras), que no admiten `out=`, más su espacio de trabajo interno (con formantes,
      dos FFT más del mismo tamaño para el cepstro);
    - `np.add.at` puede usar un buffer interno chico para la suma con índices repetidos.
    """

    def __init__(
        self, semitones: float, sample_rate: int, max_block: int, frame_size: int = 1024, oversampling: int = 4,
        formant_ratio: float | None = None,
    ) -> None:
        if not -MAX_SEMITONES <= semitones <= MAX_SEMITONES:
            raise ValueError(
                f"semitonos fuera de rango ({semitones}); usa un valor entre "
                f"{-MAX_SEMITONES:g} y {MAX_SEMITONES:g}"
            )
        if max_block <= 0:
            raise ValueError("max_block debe ser positivo")
        if formant_ratio is not None and not MIN_FORMANT_RATIO <= formant_ratio <= MAX_FORMANT_RATIO:
            raise ValueError(
                f"formant_ratio fuera de rango ({formant_ratio}); usa un valor entre "
                f"{MIN_FORMANT_RATIO:g} y {MAX_FORMANT_RATIO:g}"
            )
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

        # Formantes: envolvente cepstral y su versión estirada (todo preasignado).
        self.formant_ratio = None if formant_ratio is None else float(formant_ratio)
        if self.formant_ratio is not None:
            self._lifter = max(4, min(int(round(LIFTER_SECONDS * sample_rate)), frame_size // 4))
            self._log_mag = np.zeros(bins, dtype=np.float64)
            self._env = np.zeros(bins, dtype=np.float64)
            self._env_warp = np.zeros(bins, dtype=np.float64)
            self._env_tmp = np.zeros(bins, dtype=np.float64)
            self._fine = np.zeros(bins, dtype=np.float64)
            # Envolvente destino en el bin k = envolvente original en k / formant_ratio
            # (interpolación lineal con índices y pesos fijos).
            src = np.minimum(k / self.formant_ratio, bins - 1.0)
            idx0 = np.floor(src).astype(np.int64)
            self._warp_idx0 = idx0
            self._warp_idx1 = np.minimum(idx0 + 1, bins - 1)
            self._warp_w1 = src - idx0
            self._warp_w0 = 1.0 - self._warp_w1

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

    def reset(self) -> None:
        """Vuelve al estado inicial sin reservar memoria (buffers, fases y FIFOs a cero)."""
        for buf in (self._frame, self._accum, self._last_phase, self._sum_phase, self._in_fifo, self._out_fifo):
            buf.fill(0.0)
        self._in_len = 0
        self._out_len = self._prefill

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

        # --- Formantes: separar envolvente y estructura fina ---
        if self.formant_ratio is not None:
            source = self._split_envelope(magnitude)
        else:
            source = magnitude

        # --- Desplazamiento de tono ---
        m = self._m
        self._syn_mag.fill(0.0)
        self._syn_freq.fill(0.0)
        np.add.at(self._syn_mag, self._target, source[:m])
        shifted = true_bin[:m]
        shifted *= self._ratio  # true_bin ya no se usa después: se escala en sitio
        self._syn_freq[self._target] = shifted
        if self.formant_ratio is not None:
            # Reaplicar la envolvente (estirada) sobre los armónicos ya desplazados.
            self._syn_mag *= self._env_warp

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

    def _split_envelope(self, magnitude: np.ndarray) -> np.ndarray:
        """Calcula la envolvente cepstral (y la estirada) y devuelve la estructura fina |X| / env."""
        n, lifter = self._n, self._lifter
        log_mag = self._log_mag
        np.maximum(magnitude, 1e-9, out=log_mag)
        np.log(log_mag, out=log_mag)
        cepstrum = np.fft.irfft(log_mag, n)  # reserva inevitable (irfft no admite out=)
        cepstrum[lifter:n - lifter + 1] = 0.0  # lifter: sólo baja quefrencia
        smooth = np.fft.rfft(cepstrum)  # reserva inevitable (rfft no admite out=)
        env = self._env
        np.exp(smooth.real, out=env)
        # Envolvente estirada: env[k / formant_ratio] interpolada linealmente.
        warp, tmp = self._env_warp, self._env_tmp
        np.take(env, self._warp_idx0, out=warp)
        warp *= self._warp_w0
        np.take(env, self._warp_idx1, out=tmp)
        tmp *= self._warp_w1
        warp += tmp
        np.divide(magnitude, env, out=self._fine)
        return self._fine


class EffectChain:
    """Secuencia de etapas mono. Sin etapas, devuelve el bloque tal cual (bypass).

    Con `max_block`, la salida se recorta a [-1, 1] en un buffer preasignado (los presets lo usan
    para que ninguna combinación de efectos sature la salida). `makeup_db` es una ganancia fija
    aplicada justo antes de ese recorte (calibración de nivel del preset; sin compresor ni AGC).
    """

    def __init__(self, stages: Sequence[Stage] = (), max_block: int | None = None, makeup_db: float = 0.0) -> None:
        self._stages = tuple(stages)
        self._clip_out = np.zeros(max_block, dtype=np.float32) if max_block and self._stages else None
        self._makeup = float(10.0 ** (makeup_db / 20.0))
        # Buffers del limitador suave (sólo hacen falta si la compensación sube el nivel).
        size = max_block if (max_block and self._makeup > 1.0) else 0
        self._lim_abs = np.zeros(size, dtype=np.float32)
        self._lim_mask = np.zeros(size, dtype=bool)

    @property
    def latency_samples(self) -> int:
        return sum(stage.latency_samples for stage in self._stages)

    def reset(self) -> None:
        """Borra el estado de todas las etapas que lo admiten (p. ej. la cola de un eco)."""
        for stage in self._stages:
            reset = getattr(stage, "reset", None)
            if reset is not None:
                reset()

    def process(self, block: np.ndarray) -> np.ndarray:
        for stage in self._stages:
            block = stage.process(block)
        if self._clip_out is not None:
            out = self._clip_out[: len(block)]
            if self._makeup > 1.0:
                np.multiply(block, self._makeup, out=out, casting="same_kind")
                self._soft_limit(out)
            elif self._makeup != 1.0:
                np.multiply(block, self._makeup, out=out, casting="same_kind")
                np.clip(out, -1.0, 1.0, out=out)
            else:
                np.clip(block, -1.0, 1.0, out=out)
            return out
        return block

    # Por debajo de este nivel la señal pasa intacta; por encima se comprime con tanh hacia 1.
    _KNEE = 0.7

    def _soft_limit(self, out: np.ndarray) -> None:
        """Limitador suave en el lugar: evita aplanar picos en ±1 cuando la compensación sube el nivel."""
        n = len(out)
        knee = self._KNEE
        mag = self._lim_abs[:n]
        mask = self._lim_mask[:n]
        np.abs(out, out=mag)
        np.greater(mag, knee, out=mask)
        if not mask.any():
            return
        # |y| = knee + (1 - knee) * tanh((|x| - knee) / (1 - knee)), conservando el signo de x.
        np.subtract(mag, knee, out=mag)
        mag /= 1.0 - knee
        np.tanh(mag, out=mag)
        mag *= 1.0 - knee
        mag += knee
        np.copysign(mag, out, out=mag)
        np.copyto(out, mag, where=mask)


class RingModulator:
    """Modulación en anillo (voz de robot): multiplica la voz por una portadora senoidal.

    La fase de la portadora continúa entre bloques (sin clics). `mix` mezcla seco/modulado:
    salida = x * ((1 - mix) + mix * sin(fase)). Todo se calcula en buffers preasignados.
    """

    def __init__(self, frequency: float, mix: float, sample_rate: int, max_block: int) -> None:
        self._increment = 2.0 * math.pi * frequency / sample_rate
        self._mix = float(mix)
        self._phase = 0.0
        # Fases relativas dentro de un bloque (0, inc, 2·inc, ...), precalculadas.
        self._ramp = np.arange(max_block, dtype=np.float64) * self._increment
        self._carrier = np.zeros(max_block, dtype=np.float64)
        self._out = np.zeros(max_block, dtype=np.float32)

    @property
    def latency_samples(self) -> int:
        return 0

    def reset(self) -> None:
        self._phase = 0.0

    def process(self, block: np.ndarray) -> np.ndarray:
        n = len(block)
        carrier = self._carrier[:n]
        np.add(self._ramp[:n], self._phase, out=carrier)
        np.sin(carrier, out=carrier)
        carrier *= self._mix
        carrier += 1.0 - self._mix
        out = self._out[:n]
        np.multiply(block, carrier, out=out, casting="same_kind")
        self._phase = (self._phase + n * self._increment) % (2.0 * math.pi)
        return out


class BreathStage:
    """Respiración suave en agudos ("aire") que sigue a la voz.

    Suma ruido blanco (Generator propio con semilla fija) filtrado a ~2-8 kHz, con amplitud
    proporcional a la envolvente de la voz: RMS por bloque de la entrada, suavizada con ataque y
    liberación, y ganancia en rampa lineal dentro del bloque (sin "zipper noise"). Con la
    envolvente por debajo de un umbral la compuerta cierra: silencio entra, silencio sale.
    `amount` va de 0 a 1; con 0 la etapa devuelve la entrada sin tocarla. No agrega latencia
    (el ruido no está alineado con nada). Buffers preasignados; sólo pedalboard reserva su salida.
    """

    # Nivel del ruido con amount=1: ~-15 dB respecto de la voz (RMS), medido en la vocal de prueba.
    _LEVEL_DB = -15.0
    # RMS del ruido blanco filtrado a 2-8 kHz (~raiz(6/24)): se compensa para fijar el nivel.
    _BAND_RMS = 0.5
    _GATE_RMS = 1e-3  # ~-60 dBFS: por debajo no se agrega ruido
    _ATTACK_S = 0.005
    _RELEASE_S = 0.04  # al callar, la compuerta cierra en ~0,2 s (sin cola de siseo)

    def __init__(self, amount: float, sample_rate: int, max_block: int, seed: int = 0x5EED) -> None:
        if not 0.0 <= amount <= 1.0:  # también rechaza NaN
            raise ValueError(f"amount fuera de rango ({amount}); usa un valor entre 0 y 1")
        import pedalboard  # import diferido: sólo al construir presets

        self._amount = float(amount)
        self._scale = self._amount * 10.0 ** (self._LEVEL_DB / 20.0) / self._BAND_RMS
        self._sr = sample_rate
        self._rng = np.random.default_rng(seed)
        self._rng_state = self._rng.bit_generator.state  # para que reset() repita la misma secuencia
        # Filtro del ruido: 2 pasa-altos a 2 kHz y 2 pasa-bajos a 8 kHz (12 dB/octava cada lado).
        board = pedalboard.Pedalboard([
            pedalboard.HighpassFilter(cutoff_frequency_hz=2000.0), pedalboard.HighpassFilter(cutoff_frequency_hz=2000.0),
            pedalboard.LowpassFilter(cutoff_frequency_hz=8000.0), pedalboard.LowpassFilter(cutoff_frequency_hz=8000.0),
        ])
        self._filter = PedalboardStage(board, sample_rate, max_block)
        self._noise = np.zeros(max_block, dtype=np.float32)
        self._gain = np.zeros(max_block, dtype=np.float32)
        self._unit = np.arange(1, max_block + 1, dtype=np.float32)  # 1..n para la rampa lineal
        self._out = np.zeros(max_block, dtype=np.float32)
        self._env = 0.0
        self._last_gain = 0.0

    @property
    def latency_samples(self) -> int:
        return 0

    def reset(self) -> None:
        """Envolvente, rampa y filtro a cero; el ruido vuelve a empezar la misma secuencia."""
        self._env = 0.0
        self._last_gain = 0.0
        self._filter.reset()
        self._rng.bit_generator.state = self._rng_state

    def process(self, block: np.ndarray) -> np.ndarray:
        n = len(block)
        if self._amount == 0.0 or n == 0:
            return block  # bloque vacío: nada que medir ni sumar, el estado no cambia
        # Envolvente: RMS del bloque con ataque rápido y liberación lenta (coeficiente por bloque).
        rms = math.sqrt(float(np.dot(block, block)) / n) if n else 0.0
        tau = self._ATTACK_S if rms > self._env else self._RELEASE_S
        coef = math.exp(-n / (tau * self._sr))
        self._env = rms + (self._env - rms) * coef
        target = self._env * self._scale if self._env >= self._GATE_RMS else 0.0
        start = self._last_gain
        self._last_gain = target
        if target == 0.0 and start == 0.0:
            return block  # compuerta cerrada: no se suma nada
        noise = self._noise[:n]
        self._rng.standard_normal(dtype=np.float32, out=noise)
        shaped = self._filter.process(noise)
        # Rampa lineal de la ganancia: start -> target a lo largo del bloque.
        gain = self._gain[:n]
        np.multiply(self._unit[:n], (target - start) / n, out=gain)
        gain += start
        out = self._out[:n]
        np.multiply(shaped, gain, out=out)
        out += block
        return out


class PedalboardStage:
    """Envuelve un `pedalboard.Pedalboard` (o cualquier callable compatible) para streaming.

    Algunos plugins con latencia interna devuelven menos muestras que las recibidas cuando se
    llaman con `reset=False`. Esta etapa siempre devuelve exactamente `len(block)` muestras:
    acumula la salida en un FIFO preasignado y, si falta audio, antepone silencio una única vez
    (esa espera queda reportada en `latency_samples`).

    La latencia conocida (`expected_latency` o la mayor medida) se conserva tras `reset()`: el FIFO
    arranca con ese silencio, así no crece en cada reset y `ChainSwitcher` retrasa bien su rampa.
    """

    def __init__(
        self, board: Callable[..., np.ndarray], sample_rate: int, max_block: int, expected_latency: int = 0
    ) -> None:
        self._board = board
        self._sample_rate = float(sample_rate)
        self._fifo = np.zeros(4 * max_block + expected_latency, dtype=np.float32)
        self._latency = expected_latency
        self._len = expected_latency  # el FIFO ya contiene ese silencio inicial
        self._out = np.zeros(max_block, dtype=np.float32)

    @property
    def latency_samples(self) -> int:
        return self._latency

    def reset(self) -> None:
        """Borra colas de delay/reverb del board y vuelve a llenar el FIFO con la latencia conocida."""
        reset = getattr(self._board, "reset", None)
        if reset is not None:
            reset()
        self._fifo[: self._latency] = 0.0
        self._len = self._latency

    def process(self, block: np.ndarray) -> np.ndarray:
        n = len(block)
        # pedalboard reserva su propio array de salida (inevitable desde Python).
        produced = self._board(block, self._sample_rate, reset=False)
        if produced.ndim > 1:
            produced = produced[0]
        m = len(produced)
        out = self._out[:n]
        if self._len == 0 and m == n:
            out[:] = produced  # caso normal: sin FIFO
            return out
        cap = len(self._fifo)
        if self._len + m > cap:  # no debería pasar; se descarta lo más viejo
            drop = self._len + m - cap
            self._fifo[: self._len - drop] = self._fifo[drop:self._len]
            self._len -= drop
        self._fifo[self._len:self._len + m] = produced
        self._len += m
        if self._len < n:
            # Falta audio: se antepone silencio y la latencia crece en esa cantidad.
            deficit = n - self._len
            self._fifo[deficit:deficit + self._len] = self._fifo[: self._len]  # numpy maneja el solape
            self._fifo[:deficit] = 0.0
            self._len = n
            self._latency += deficit
        out[:] = self._fifo[:n]
        remaining = self._len - n
        self._fifo[:remaining] = self._fifo[n:self._len]
        self._len = remaining
        return out


def build_pitch_chain(semitones: float, sample_rate: int, max_block: int) -> EffectChain:
    """Cadena de la Fase 1: sólo cambio de tono (0 semitonos = voz original)."""
    if semitones == 0:
        return EffectChain()
    return EffectChain([PitchShifter(semitones, sample_rate, max_block)])


# --- Presets (Fase 2) ---------------------------------------------------------------------


@dataclass(frozen=True)
class ParamSpec:
    """Parámetro ajustable de un preset (rango cerrado [minimum, maximum])."""

    name: str
    label: str
    minimum: float
    maximum: float
    default: float
    step: float
    unit: str = ""

    def describe(self) -> str:
        unit = f" {self.unit}" if self.unit else ""
        return f"{self.name}: {self.minimum:g} a {self.maximum:g}{unit} (por defecto {self.default:g})"


@dataclass(frozen=True)
class PresetSpec:
    """Preset: identificador, nombre visible, parámetros y función que construye sus etapas."""

    slug: str
    label: str
    params: tuple[ParamSpec, ...]
    build: Callable[[Mapping[str, float], int, int], list[Stage]]
    # Ganancia fija de compensación (dB) para que, con los parámetros por defecto, el nivel RMS de
    # una señal tipo voz quede a ±1,5 dB del de entrada (ver `_MAKEUP_DB`).
    makeup_db: float = 0.0

    def describe_params(self, params: Mapping[str, float]) -> str:
        """Texto tipo "frecuencia=80 Hz, intensidad=1" para los logs."""
        parts = []
        for p in self.params:
            unit = f" {p.unit}" if p.unit else ""
            parts.append(f"{p.name}={params[p.name]:g}{unit}")
        return ", ".join(parts)


def _board(plugins: Sequence[Any], sample_rate: int, max_block: int) -> PedalboardStage:
    import pedalboard  # import diferido: sólo al construir presets

    return PedalboardStage(pedalboard.Pedalboard(list(plugins)), sample_rate, max_block)


def _build_grave(p: Mapping[str, float], sr: int, max_block: int) -> list[Stage]:
    import pedalboard

    # Lowpass suave: quita el brillo artificial que deja bajar el tono.
    return [PitchShifter(p["semitonos"], sr, max_block),
            _board([pedalboard.LowpassFilter(cutoff_frequency_hz=4500.0)], sr, max_block)]


def _build_aguda(p: Mapping[str, float], sr: int, max_block: int) -> list[Stage]:
    return [PitchShifter(p["semitonos"], sr, max_block)]


def _build_robot(p: Mapping[str, float], sr: int, max_block: int) -> list[Stage]:
    return [RingModulator(p["frecuencia"], p["intensidad"], sr, max_block)]


def _build_radio(p: Mapping[str, float], sr: int, max_block: int) -> list[Stage]:
    import pedalboard

    intensity = p["intensidad"]
    drive_db = 3.0 + 22.0 * intensity
    # Banda telefónica ~300-3400 Hz: filtros de 1er orden duplicados (12 dB/octava) antes y
    # después de la distorsión, para que los armónicos nuevos también queden en la banda.
    band = [pedalboard.HighpassFilter(cutoff_frequency_hz=300.0), pedalboard.HighpassFilter(cutoff_frequency_hz=300.0),
            pedalboard.LowpassFilter(cutoff_frequency_hz=3400.0), pedalboard.LowpassFilter(cutoff_frequency_hz=3400.0)]
    plugins = [*band, pedalboard.Distortion(drive_db=drive_db),
               pedalboard.HighpassFilter(cutoff_frequency_hz=300.0), pedalboard.LowpassFilter(cutoff_frequency_hz=3400.0),
               # Compensación de ganancia: la distorsión sube mucho el nivel percibido.
               pedalboard.Gain(gain_db=-0.4 * drive_db)]
    return [_board(plugins, sr, max_block)]


def _build_eco(p: Mapping[str, float], sr: int, max_block: int) -> list[Stage]:
    import pedalboard

    size, mix = p["tamano"], p["mezcla"]
    plugins = [
        pedalboard.Delay(delay_seconds=0.08 + 0.32 * size, feedback=0.2 + 0.4 * size, mix=0.6 * mix),
        pedalboard.Reverb(room_size=0.3 + 0.65 * size, damping=0.4, wet_level=0.5 * mix, dry_level=1.0 - 0.4 * mix),
    ]
    return [_board(plugins, sr, max_block)]


def _build_demonio(p: Mapping[str, float], sr: int, max_block: int) -> list[Stage]:
    import pedalboard

    drive_db = 4.0 + 20.0 * p["intensidad"]
    plugins = [pedalboard.Distortion(drive_db=drive_db),
               pedalboard.LowpassFilter(cutoff_frequency_hz=3000.0),
               pedalboard.Gain(gain_db=-0.3 * drive_db)]
    return [PitchShifter(p["semitonos"], sr, max_block), _board(plugins, sr, max_block)]


def _build_ardilla(p: Mapping[str, float], sr: int, max_block: int) -> list[Stage]:
    import pedalboard

    # Highpass: una voz de ardilla no tiene graves.
    return [PitchShifter(p["semitonos"], sr, max_block),
            _board([pedalboard.HighpassFilter(cutoff_frequency_hz=200.0)], sr, max_block)]


def _build_femenina(p: Mapping[str, float], sr: int, max_block: int) -> list[Stage]:
    import pedalboard

    # Tono y formantes independientes: formantes=0 preserva la envolvente; >0 la sube ese porcentaje.
    # El vocoder va primero: filtrar antes cambia la envolvente que estima (medido: un pasa-altos
    # previo corría F1 de ~700 a ~610 Hz en la vocal de prueba).
    shifter = PitchShifter(p["tono"], sr, max_block, formant_ratio=1.0 + p["formantes"] / 100.0)
    plugins: list[Any] = [
        # Pasa-altos ~130 Hz (2 de 1er orden = 12 dB/octava): quita retumbe y zumbido.
        pedalboard.HighpassFilter(cutoff_frequency_hz=130.0),
        pedalboard.HighpassFilter(cutoff_frequency_hz=130.0),
        # Recorte suave en 200-400 Hz: menos "pecho" en la voz.
        pedalboard.PeakFilter(cutoff_frequency_hz=300.0, gain_db=-4.0, q=0.9),
    ]
    # Realce de presencia 3-6 kHz: 0 a +6 dB según brillo (0 = plano, sin filtro).
    presence_db = 6.0 * p["brillo"] / 100.0
    if presence_db > 0.0:
        plugins.append(pedalboard.PeakFilter(cutoff_frequency_hz=4200.0, gain_db=presence_db, q=0.8))
    # El recorte final a [-1, 1] lo hace EffectChain (build_preset).
    stages: list[Stage] = [shifter]
    if p["aire"] > 0.0:
        # Respiración tras el vocoder (sigue a la voz ya desplazada); el EQ posterior la moldea con brillo.
        stages.append(BreathStage(p["aire"] / 100.0, sr, max_block))
    stages.append(_board(plugins, sr, max_block))
    return stages


_SEMITONOS = "Semitonos"
_INTENSIDAD = ParamSpec("intensidad", "Intensidad", 0.0, 1.0, 0.5, 0.1)

# Compensación de nivel de los presets con cambio de tono/formantes (parámetros por defecto).
# Medido con la señal tipo voz de tests/test_presets.py (vocales a 110/140/180 Hz por resonadores
# + ráfagas de ruido rosado), RMS de salida respecto de entrada sin compensar: grave -0,87 dB,
# aguda -3,04 dB, demonio +6,66 dB (la distorsión), ardilla -5,11 dB (el vocoder y el pasa-altos),
# femenina -6,00 dB (vocoder con envolvente + recorte de 200-400 Hz). Con otros parámetros el
# nivel puede variar algo: es una ganancia fija, no un control automático.
_MAKEUP_DB = {"grave": 0.9, "aguda": 3.0, "demonio": -6.7, "ardilla": 5.1, "femenina": 6.0}

# Registro ordenado: el orden define las teclas 1-8 de la consola (y los botones de la GUI).
PRESETS: dict[str, PresetSpec] = {
    spec.slug: spec
    for spec in (
        PresetSpec("grave", "Grave", (ParamSpec("semitonos", _SEMITONOS, -12, -1, -5, 1, "st"),), _build_grave,
                   makeup_db=_MAKEUP_DB["grave"]),
        PresetSpec("aguda", "Aguda", (ParamSpec("semitonos", _SEMITONOS, 1, 12, 4, 1, "st"),), _build_aguda,
                   makeup_db=_MAKEUP_DB["aguda"]),
        PresetSpec("robot", "Robot", (ParamSpec("frecuencia", "Frecuencia", 30, 200, 80, 10, "Hz"),
                                      ParamSpec("intensidad", "Intensidad", 0.0, 1.0, 1.0, 0.1)), _build_robot),
        PresetSpec("radio", "Radio/Teléfono", (_INTENSIDAD,), _build_radio),
        PresetSpec("eco", "Eco/Cueva", (ParamSpec("tamano", "Tamaño", 0.0, 1.0, 0.6, 0.1),
                                        ParamSpec("mezcla", "Mezcla", 0.0, 1.0, 0.4, 0.1)), _build_eco),
        PresetSpec("demonio", "Demonio", (ParamSpec("semitonos", _SEMITONOS, -12, -4, -7, 1, "st"),
                                          _INTENSIDAD), _build_demonio, makeup_db=_MAKEUP_DB["demonio"]),
        PresetSpec("ardilla", "Ardilla", (ParamSpec("semitonos", _SEMITONOS, 6, 12, 9, 1, "st"),), _build_ardilla,
                   makeup_db=_MAKEUP_DB["ardilla"]),
        PresetSpec("femenina", "Voz femenina", (ParamSpec("tono", "Tono", 3, 8, 5, 1, "st"),
                                                ParamSpec("formantes", "Formantes", 0, 25, 15, 1, "%"),
                                                ParamSpec("brillo", "Brillo", 0, 100, 50, 5),
                                                ParamSpec("aire", "Aire", 0, 100, 20, 5)), _build_femenina,
                   makeup_db=_MAKEUP_DB["femenina"]),
    )
}


def get_preset(slug: str) -> PresetSpec:
    """Devuelve el preset o lanza ValueError con las opciones válidas."""
    try:
        return PRESETS[slug]
    except KeyError:
        raise ValueError(f"Preset desconocido '{slug}'. Opciones: {', '.join(PRESETS)}") from None


def resolve_params(slug: str, params: Mapping[str, float] | None = None) -> dict[str, float]:
    """Completa con valores por defecto y valida nombres y rangos (ValueError en español)."""
    spec = get_preset(slug)
    by_name = {p.name: p for p in spec.params}
    resolved = {p.name: float(p.default) for p in spec.params}
    for name, value in (params or {}).items():
        param = by_name.get(name)
        if param is None:
            raise ValueError(
                f"Parámetro desconocido '{name}' para el preset '{spec.label}'. "
                f"Parámetros válidos: {', '.join(by_name)}"
            )
        value = float(value)
        if not param.minimum <= value <= param.maximum:  # también rechaza NaN
            raise ValueError(
                f"El parámetro '{name}' del preset '{spec.label}' debe estar entre "
                f"{param.minimum:g} y {param.maximum:g} (recibido: {value:g})"
            )
        resolved[name] = value
    return resolved


def build_preset(
    slug: str, params: Mapping[str, float] | None, sample_rate: int, max_block: int
) -> EffectChain:
    """Construye la cadena de un preset (fuera del hilo de audio): etapas, compensación de nivel fija
    y recorte final a [-1, 1]."""
    resolved = resolve_params(slug, params)
    spec = PRESETS[slug]
    stages = spec.build(resolved, sample_rate, max_block)
    return EffectChain(stages, max_block=max_block, makeup_db=spec.makeup_db)
