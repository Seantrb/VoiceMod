"""Motor de audio: captura del micrófono, procesamiento y envío a una o más salidas.

Arquitectura (ver CLAUDE.md, "Decisión de audio"):

    InputStream (mic) --callback--> EffectChain --> RingBuffer --> OutputStream (CABLE Input)
                                                  \\-> RingBuffer --> OutputStream (monitor, fase 3)

Los callbacks corren en hilos de PortAudio, separados del hilo principal/GUI. Cada
salida tiene su propio ring buffer preasignado, lo que absorbe la deriva de reloj
entre el micrófono USB y VB-Cable a costa de ~1 bloque de latencia.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from voicemod.effects import EffectChain

logger = logging.getLogger(__name__)

# Si no llega audio del micrófono durante este tiempo, se asume desconexión.
INPUT_TIMEOUT_S = 1.5


class AudioEngineError(RuntimeError):
    """Error de audio con un mensaje apto para mostrar al usuario."""


class RingBuffer:
    """Jitter buffer circular mono, preasignado, de un productor y un consumidor.

    WASAPI entrega los callbacks en ráfagas (~2 bloques juntos cada ~10 ms), así que
    entrada y salida no se alternan bloque a bloque. Por eso:
    - Priming: la lectura entrega silencio hasta que hay `target` muestras acumuladas.
    - Underrun: si falta audio, rellena con silencio y vuelve a hacer priming
      (un solo hueco en vez de muchos clics seguidos).
    - High-water: si se acumulan más de `high_water` muestras (deriva de reloj), se
      descartan las más viejas hasta volver a `target`, para acotar la latencia.
    - Si no cabe lo escrito (overrun), se descarta lo más viejo.
    """

    def __init__(self, capacity: int, target: int = 0, high_water: int | None = None) -> None:
        if capacity <= 0:
            raise ValueError("capacity debe ser positiva")
        if not 0 <= target <= capacity:
            raise ValueError("target debe estar entre 0 y capacity")
        self._data = np.zeros(capacity, dtype=np.float32)
        self._capacity = capacity
        self._target = target
        self._high_water = capacity if high_water is None else min(high_water, capacity)
        self._priming = target > 0
        self._read = 0
        self._available = 0
        self._lock = threading.Lock()
        self.underruns = 0
        self.overruns = 0

    @property
    def available(self) -> int:
        return self._available

    def write(self, samples: np.ndarray) -> None:
        """Agrega muestras; si no caben, se pisan las más viejas."""
        n = len(samples)
        if n == 0:
            return
        cap = self._capacity
        with self._lock:
            if n >= cap:
                # Sólo sobreviven las últimas `cap` muestras.
                samples = samples[n - cap:]
                n = cap
            overflow = self._available + n - cap
            if overflow > 0:
                self._read = (self._read + overflow) % cap
                self._available -= overflow
                self.overruns += 1
            start = (self._read + self._available) % cap
            first = min(n, cap - start)
            self._data[start:start + first] = samples[:first]
            if first < n:
                self._data[: n - first] = samples[first:]
            self._available += n
            if self._available > self._high_water:
                excess = self._available - self._target
                self._read = (self._read + excess) % cap
                self._available -= excess
                self.overruns += 1

    def read_into(self, out: np.ndarray) -> int:
        """Llena `out`; devuelve cuántas muestras reales se leyeron (el resto es silencio)."""
        wanted = len(out)
        cap = self._capacity
        with self._lock:
            if self._priming:
                if self._available < max(self._target, 1):
                    out[:] = 0.0
                    return 0
                self._priming = False
            n = min(wanted, self._available)
            first = min(n, cap - self._read)
            out[:first] = self._data[self._read:self._read + first]
            if first < n:
                out[first:n] = self._data[: n - first]
            self._read = (self._read + n) % cap
            self._available -= n
            if n < wanted:
                out[n:] = 0.0
                self.underruns += 1
                self._priming = self._target > 0
        return n


@dataclass(frozen=True)
class LatencyReport:
    """Desglose de la latencia estimada de punta a punta, en milisegundos."""

    input_ms: float
    output_ms: float
    block_ms: float
    ring_ms: float
    effect_ms: float

    @property
    def total_ms(self) -> float:
        return self.input_ms + self.output_ms + self.block_ms + self.ring_ms + self.effect_ms

    def describe(self) -> str:
        return (
            f"entrada {self.input_ms:.1f} ms + bloque {self.block_ms:.1f} ms + "
            f"efecto {self.effect_ms:.1f} ms + buffer {self.ring_ms:.1f} ms + "
            f"salida {self.output_ms:.1f} ms = total ~{self.total_ms:.1f} ms"
        )


def estimate_latency(
    input_latency_s: float,
    output_latency_s: float,
    blocksize: int,
    sample_rate: int,
    effect_latency_samples: int,
    ring_blocks: float = 1.0,
) -> LatencyReport:
    """Estima la latencia: dispositivos + bloque capturado + ring buffer (~1 bloque) + efecto."""
    block_ms = blocksize / sample_rate * 1000.0
    return LatencyReport(
        input_ms=input_latency_s * 1000.0,
        output_ms=output_latency_s * 1000.0,
        block_ms=block_ms,
        ring_ms=block_ms * ring_blocks,
        effect_ms=effect_latency_samples / sample_rate * 1000.0,
    )


def _interrupted_message(device_name: str) -> str:
    """Mensaje para el usuario cuando un dispositivo deja de entregar/recibir audio."""
    return (
        f"Se interrumpió el audio de '{device_name}'. ¿Se desconectó el dispositivo? "
        "Vuelve a conectarlo y ejecuta el programa de nuevo."
    )


@dataclass(frozen=True)
class Endpoint:
    """Dispositivo a abrir: índice de PortAudio, nombre legible y si es WASAPI."""

    index: int
    name: str
    wasapi: bool


class AudioEngine:
    """Abre el micrófono y las salidas, y procesa el audio en los hilos de PortAudio."""

    def __init__(
        self,
        input_device: Endpoint,
        output_devices: Sequence[Endpoint],
        sample_rate: int,
        blocksize: int,
        chain: EffectChain,
        target_blocks: int = 2,
        high_water_blocks: int = 6,
    ) -> None:
        if not output_devices:
            raise ValueError("se necesita al menos una salida")
        self._input = input_device
        self._outputs = tuple(output_devices)
        self._sample_rate = sample_rate
        self._blocksize = blocksize
        self._chain = chain
        # Nivel objetivo del jitter buffer: cubre una ráfaga de WASAPI (~2 bloques de 256).
        self._target_blocks = target_blocks
        self._rings = [
            RingBuffer(
                capacity=blocksize * (high_water_blocks + 2),
                target=blocksize * target_blocks,
                high_water=blocksize * high_water_blocks,
            )
            for _ in self._outputs
        ]
        # Un buffer de lectura por salida, preasignado (el callback no reserva memoria).
        self._scratch = [np.zeros(blocksize * 4, dtype=np.float32) for _ in self._outputs]
        self._streams: list[Any] = []
        # Nombre del dispositivo de cada stream (mismo orden que `_streams`) para los mensajes.
        self._stream_names: list[str] = []
        self._input_stream: Any = None
        self._running = False
        self._last_input = 0.0
        self._stream_error: str | None = None
        self.callback_errors = 0
        self.status_flags = 0

    # --- ciclo de vida -------------------------------------------------------------

    def start(self) -> None:
        """Abre e inicia las salidas y luego el micrófono. Lanza `AudioEngineError` si falla.

        Ante cualquier fallo (incluido Ctrl+C a mitad de arranque) se cierran los streams ya
        abiertos; las excepciones que no son `Exception` (KeyboardInterrupt) se relanzan tal cual.
        """
        import sounddevice as sd

        # Un arranque nuevo olvida el error de una sesión anterior.
        self._stream_error = None
        try:
            for endpoint, ring, scratch in zip(self._outputs, self._rings, self._scratch):
                stream = sd.OutputStream(
                    device=endpoint.index,
                    channels=1,
                    samplerate=self._sample_rate,
                    blocksize=self._blocksize,
                    dtype="float32",
                    latency="low",
                    callback=self._make_output_callback(ring, scratch),
                    finished_callback=self._make_finished_callback(endpoint.name),
                    extra_settings=self._extra_settings(endpoint),
                )
                self._streams.append(stream)
                self._stream_names.append(endpoint.name)
            self._input_stream = sd.InputStream(
                device=self._input.index,
                channels=1,
                samplerate=self._sample_rate,
                blocksize=self._blocksize,
                dtype="float32",
                latency="low",
                callback=self._on_input,
                finished_callback=self._make_finished_callback(self._input.name),
                extra_settings=self._extra_settings(self._input),
            )
            self._streams.append(self._input_stream)
            self._stream_names.append(self._input.name)
            for stream in self._streams:
                stream.start()
            # Recién ahora corre el plazo de "sin audio": un arranque lento de WASAPI no es
            # una desconexión.
            self._last_input = time.monotonic()
            self._running = True
        except BaseException as exc:
            self.stop()
            if not isinstance(exc, Exception):
                raise  # Ctrl+C / salida del intérprete: ya se cerró todo
            raise AudioEngineError(
                f"No se pudo abrir el audio ({type(exc).__name__}: {exc}). Revisa que los dispositivos "
                f"estén conectados, que no los use otra app en modo exclusivo y que admitan "
                f"{self._sample_rate} Hz."
            ) from exc
        logger.info("Audio iniciado: %s -> %s", self._input.name, ", ".join(o.name for o in self._outputs))

    def stop(self) -> None:
        """Detiene y cierra todos los streams (idempotente)."""
        self._running = False
        for stream in self._streams:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001 - al cerrar no importa el motivo
                logger.debug("Error al cerrar un stream", exc_info=True)
        self._streams.clear()
        self._stream_names.clear()
        self._input_stream = None

    def __enter__(self) -> AudioEngine:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    # --- estado ----------------------------------------------------------------------

    def latency_report(self) -> LatencyReport:
        """Latencia estimada usando la latencia real reportada por los streams abiertos."""
        input_latency = float(self._input_stream.latency) if self._input_stream is not None else 0.0
        output_latency = float(self._streams[0].latency) if len(self._streams) > 1 else 0.0
        return estimate_latency(
            input_latency, output_latency, self._blocksize, self._sample_rate,
            self._chain.latency_samples, ring_blocks=self._target_blocks,
        )

    def check_health(self) -> str | None:
        """Devuelve un mensaje de error si el audio se cortó (p. ej. micrófono desconectado)."""
        if self._stream_error is not None:
            return self._stream_error
        if not self._running:
            return None
        for stream, name in zip(self._streams, self._stream_names):
            # Un stream que dejó de estar activo sin que lo pidiéramos: dispositivo perdido.
            if not stream.active:
                return _interrupted_message(name)
        if time.monotonic() - self._last_input > INPUT_TIMEOUT_S:
            return (
                f"No llega audio del micrófono '{self._input.name}'. ¿Se desconectó? "
                "Vuelve a conectarlo y ejecuta el programa de nuevo."
            )
        return None

    @property
    def underruns(self) -> int:
        return sum(ring.underruns for ring in self._rings)

    @property
    def overruns(self) -> int:
        return sum(ring.overruns for ring in self._rings)

    # --- callbacks (hilos de PortAudio: nada de trabajo pesado ni logging) ----------------

    def _on_input(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        if status:
            self.status_flags += 1
        self._last_input = time.monotonic()
        mono = indata[:, 0]
        try:
            processed = self._chain.process(mono)
        except Exception:  # noqa: BLE001 - nunca romper el hilo de audio; se cae a voz original
            self.callback_errors += 1
            processed = mono
        for ring in self._rings:
            ring.write(processed)

    @staticmethod
    def _make_output_callback(
        ring: RingBuffer, scratch: np.ndarray
    ) -> Callable[[np.ndarray, int, Any, Any], None]:
        def callback(outdata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            buf = scratch[:frames]
            ring.read_into(buf)
            outdata[:, 0] = buf

        return callback

    def _make_finished_callback(self, device_name: str) -> Callable[[], None]:
        def finished() -> None:
            # Si el stream termina sin que lo pidamos, casi siempre es un dispositivo desconectado.
            # Se conserva tras stop() para que el fallo inesperado siga visible.
            if self._running and self._stream_error is None:
                self._stream_error = _interrupted_message(device_name)

        return finished

    @staticmethod
    def _extra_settings(endpoint: Endpoint) -> Any:
        if not endpoint.wasapi:
            return None
        import sounddevice as sd

        # auto_convert permite pedir 48 kHz/mono aunque el formato compartido del dispositivo difiera.
        return sd.WasapiSettings(auto_convert=True)
