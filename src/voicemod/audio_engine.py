"""Motor de audio: captura del micrófono, procesamiento y envío a una o más salidas.

Arquitectura (ver CLAUDE.md, "Decisión de audio"):

    InputStream (mic) --callback--> ChainSwitcher(EffectChain) --> RingBuffer --> OutputStream (CABLE Input)
                                                  \\-> RingBuffer --> OutputStream (monitor, opcional)

Los callbacks corren en hilos de PortAudio, separados del hilo principal/GUI. Cada
salida tiene su propio ring buffer preasignado, lo que absorbe la deriva de reloj
entre el micrófono USB y VB-Cable a costa de ~1 bloque de latencia.

Los presets se cambian en caliente con `ChainSwitcher`: el hilo principal construye la cadena
nueva y la pide; el callback hace un crossfade de ~30 ms entre la cadena vieja y la nueva.

Fase 3: la salida de monitoreo se agrega o quita con el audio corriendo (`set_monitor`) sin tocar
el camino a CABLE Input, y el callback publica el pico de entrada/salida para los medidores.
"""

from __future__ import annotations

import logging
import math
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
# Nivel que se informa para silencio absoluto (dBFS); finito para que se serialice a JSON.
SILENCE_DB = -120.0


def peak_to_db(peak: float) -> float:
    """Convierte un pico lineal (0..1) a dBFS, con piso en `SILENCE_DB`."""
    if peak <= 0.0:
        return SILENCE_DB
    return max(SILENCE_DB, 20.0 * math.log10(peak))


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

    Medido con WASAPI (Microphone Array -> CABLE Input): los underruns ocasionales no son sólo de
    arranque. Al arrancar, la salida pide 1-2 bloques de más justo tras el priming; en régimen, el
    micrófono a veces se detiene ~35 ms y luego entrega de golpe (underrun seguido de overrun).
    Esperar 1 bloque más sólo en el primer priming no los redujo de forma medible, y 2 bloques más
    sí, pero dejaban el buffer ~2 bloques (~10 ms) más lleno en régimen: se descartó.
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
        self._lock = threading.Lock()
        self._read = 0
        self._available = 0
        self._priming = target > 0
        self.underruns = 0
        self.overruns = 0

    def reset(self) -> None:
        """Vacía el buffer, pone los contadores a cero y vuelve a hacer priming.

        Llamar sin streams corriendo (al iniciar una sesión nueva).
        """
        with self._lock:
            self._read = 0
            self._available = 0
            self._priming = self._target > 0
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


def _monitor_lost_message(device_name: str) -> str:
    """Mensaje cuando la salida de monitoreo se corta (el audio a CABLE Input sigue)."""
    return (
        f"Se interrumpió la salida de monitoreo '{device_name}'. ¿Se desconectó? "
        "Vuelve a conectarla o elige otra salida para escucharte."
    )


def _interrupted_message(device_name: str) -> str:
    """Mensaje para el usuario cuando un dispositivo deja de entregar/recibir audio."""
    return (
        f"Se interrumpió el audio de '{device_name}'. ¿Se desconectó el dispositivo? "
        "Vuelve a conectarlo y ejecuta el programa de nuevo."
    )


class ChainSwitcher:
    """Cambia de cadena de efectos en caliente con un crossfade de igual potencia, sin clics.

    - `request(chain)` lo llama el hilo principal (la cadena ya viene construida). Si llega un
      pedido durante un fade, queda en cola y sólo cuenta el último.
    - `process(block)` lo llama el callback de audio: durante el fade procesa ambas cadenas y
      mezcla vieja -> nueva con ganancias cos/sen (igual potencia: dos voces distintas no bajan
      de volumen a mitad del fade) durante `fade_ms`, usando buffers preasignados.
    - La cadena entrante se resetea en el hilo de audio justo antes del fade (al volver del
      bypass no repite la cola vieja de un eco) y su rampa empieza recién tras su latencia:
      mientras la cadena nueva todavía entrega silencio, la vieja sigue a ganancia completa.
    - Si la cadena entrante lanza en `reset()` o `process()`, se abandona, sigue la actual y se
      suma `failed_switches` (el hilo principal lo lee y avisa). Los pedidos siguientes se atienden.
    - `set_bypass(True)` hace crossfade a una cadena vacía (voz normal); `set_bypass(False)`
      vuelve a la última cadena pedida.
    """

    def __init__(self, chain: EffectChain, sample_rate: int, max_block: int, fade_ms: float = 30.0) -> None:
        self._current = chain
        self._next: EffectChain | None = None
        self._pending: EffectChain | None = None
        self._selected = chain  # última cadena pedida (la que vuelve al quitar el bypass)
        self._dry = EffectChain()
        self._bypass = False
        self._lock = threading.Lock()
        self._fade_len = max(1, round(sample_rate * fade_ms / 1000.0))
        self._fade_pos = 0
        self._fade_delay = 0
        self._max_block = max_block
        # Cambios abandonados porque la cadena nueva falló en el hilo de audio (sólo lo escribe ese hilo).
        self.failed_switches = 0
        # Buffers preasignados del callback.
        self._ramp = np.arange(1, max_block + 1, dtype=np.float32)
        self._input = np.zeros(max_block, dtype=np.float32)
        self._old = np.zeros(max_block, dtype=np.float32)
        self._gain = np.zeros(max_block, dtype=np.float32)
        self._gain_old = np.zeros(max_block, dtype=np.float32)
        self._out = np.zeros(max_block, dtype=np.float32)

    # --- hilo principal --------------------------------------------------------------

    @property
    def bypass(self) -> bool:
        return self._bypass

    @property
    def active_chain(self) -> EffectChain:
        """Cadena que sonará al terminar los fades pendientes (la pedida más reciente)."""
        with self._lock:
            if self._pending is not None:
                return self._pending
            return self._next if self._next is not None else self._current

    def request(self, chain: EffectChain) -> None:
        """Pide cambiar a `chain`; durante el bypass sólo se guarda para cuando se quite."""
        with self._lock:
            self._selected = chain
            if not self._bypass:
                self._pending = chain

    def set_bypass(self, enabled: bool) -> None:
        with self._lock:
            self._bypass = enabled
            self._pending = self._dry if enabled else self._selected

    # --- hilo de audio ---------------------------------------------------------------

    def process(self, block: np.ndarray) -> np.ndarray:
        n = len(block)
        if n > self._max_block:
            raise ValueError(f"bloque de {n} muestras mayor que max_block={self._max_block}")
        if n == 0:
            return self._out[:0]  # bloque vacío: no se consume el pedido ni avanza el fade
        if self._next is None and self._pending is not None:
            with self._lock:
                pending, self._pending = self._pending, None
            # Pedir la cadena que ya suena no hace nada (procesarla dos veces rompería su estado).
            if pending is not None and pending is not self._current:
                # Sólo este hilo procesa las cadenas: resetear aquí no compite con process().
                try:
                    pending.reset()
                    self._fade_delay = pending.latency_samples
                except Exception:  # noqa: BLE001 - nunca romper el hilo de audio: se abandona el cambio
                    self.failed_switches += 1
                else:
                    self._next = pending
                    self._fade_pos = 0
        # Copia contigua de la entrada: ambas cadenas leen lo mismo y pedalboard la acepta tal cual.
        x = self._input[:n]
        x[:] = block
        if self._next is None:
            return self._current.process(x)
        old = self._old[:n]
        old[:] = self._current.process(x)
        try:
            new = self._next.process(x)
        except Exception:  # noqa: BLE001 - la cadena nueva falló: se abandona y sigue la actual
            self.failed_switches += 1
            self._next = None
            return old
        # Avance del fade en [0, 1]: (pos + 1 .. pos + n - retardo) / fade_len, recortado.
        gain = self._gain[:n]
        np.add(self._ramp[:n], self._fade_pos - self._fade_delay, out=gain)
        gain *= 1.0 / self._fade_len
        np.clip(gain, 0.0, 1.0, out=gain)
        # Igual potencia: vieja * cos(avance·π/2) + nueva * sen(avance·π/2).
        gain *= math.pi / 2.0
        gain_old = self._gain_old[:n]
        np.cos(gain, out=gain_old)
        np.sin(gain, out=gain)
        out = self._out[:n]
        np.multiply(old, gain_old, out=out)
        np.multiply(new, gain, out=gain_old)
        out += gain_old
        self._fade_pos += n
        if self._fade_pos >= self._fade_delay + self._fade_len:
            self._current = self._next
            self._next = None
        return out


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
        monitor_device: Endpoint | None = None,
    ) -> None:
        if not output_devices:
            raise ValueError("se necesita al menos una salida")
        self._input = input_device
        self._outputs = tuple(output_devices)
        self._sample_rate = sample_rate
        self._blocksize = blocksize
        # El cambio de presets y el bypass pasan por el switcher (crossfade en el callback).
        self._switcher = ChainSwitcher(chain, sample_rate, blocksize * 4)
        # Nivel objetivo del jitter buffer: cubre una ráfaga de WASAPI (~2 bloques de 256).
        self._target_blocks = target_blocks
        self._high_water_blocks = high_water_blocks
        self._main_rings: tuple[RingBuffer, ...] = tuple(self._new_ring() for _ in self._outputs)
        # Tupla inmutable que recorre el callback de entrada: el hilo principal la reemplaza entera
        # (asignar un atributo es atómico), nunca la modifica en el lugar. Así el callback siempre ve
        # un conjunto coherente de rings aunque se agregue o quite el monitor en ese momento.
        self._rings: tuple[RingBuffer, ...] = self._main_rings
        # Un buffer de lectura por salida, preasignado (el callback no reserva memoria).
        self._scratch = [np.zeros(blocksize * 4, dtype=np.float32) for _ in self._outputs]
        # Salida de monitoreo (opcional): dispositivo deseado, su stream abierto y su error.
        self._monitor = monitor_device
        self._monitor_stream: Any = None
        self._monitor_error: str | None = None
        # Sube al abrir/cerrar el monitor: un finished_callback de un monitor ya cerrado no cuenta.
        self._monitor_token = 0
        # Picos lineales desde la última lectura (los escribe el callback, los lee el hilo principal).
        self._in_peak = 0.0
        self._out_peak = 0.0
        self._streams: list[Any] = []
        # Nombre del dispositivo de cada stream (mismo orden que `_streams`) para los mensajes.
        self._stream_names: list[str] = []
        self._input_stream: Any = None
        self._running = False
        self._last_input = 0.0
        self._stream_error: str | None = None
        # Sesión actual (sube en cada start): un aviso tardío de un stream viejo no cuenta.
        self._session = 0
        self.callback_errors = 0
        self.status_flags = 0

    # --- ciclo de vida -------------------------------------------------------------

    def start(self) -> None:
        """Abre e inicia las salidas y luego el micrófono. Lanza `AudioEngineError` si falla.

        Ante cualquier fallo (incluido Ctrl+C a mitad de arranque) se cierran los streams ya
        abiertos; las excepciones que no son `Exception` (KeyboardInterrupt) se relanzan tal cual.
        """
        import sounddevice as sd

        # Un arranque nuevo olvida el error, los contadores y el audio de una sesión anterior
        # (todavía no corre ningún callback: es seguro tocar los rings).
        self._session += 1
        self._stream_error = None
        self.callback_errors = 0
        self.status_flags = 0
        self._monitor_error = None
        self._in_peak = self._out_peak = 0.0
        self._rings = self._main_rings
        for ring in self._main_rings:
            ring.reset()
        try:
            for endpoint, ring, scratch in zip(self._outputs, self._main_rings, self._scratch):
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
        if self._monitor is not None:
            # El monitor es opcional: si falla, el audio a CABLE Input sigue y se informa aparte.
            try:
                self._open_monitor(self._monitor)
            except Exception as exc:  # noqa: BLE001 - cualquier fallo del monitor no es fatal
                self._monitor_error = self._monitor_open_message(self._monitor, exc)
                logger.warning("%s", self._monitor_error)
            except BaseException:
                self.stop()  # Ctrl+C a mitad de arranque: no dejar streams abiertos
                raise

    def stop(self) -> None:
        """Detiene y cierra todos los streams (idempotente). Recuerda el monitor para el próximo start."""
        self._running = False
        self._close_monitor()
        for stream in self._streams:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001 - al cerrar no importa el motivo
                logger.debug("Error al cerrar un stream", exc_info=True)
        self._streams.clear()
        self._stream_names.clear()
        self._input_stream = None

    # --- salida de monitoreo (hilo principal) ------------------------------------------

    @property
    def monitor_device(self) -> Endpoint | None:
        """Salida de monitoreo elegida (None = sin monitoreo)."""
        return self._monitor

    @property
    def monitor_error(self) -> str | None:
        """Mensaje si el monitor no se pudo abrir o se cortó; el camino a CABLE Input no se ve afectado."""
        if self._monitor_error is not None:
            return self._monitor_error
        stream = self._monitor_stream
        if self._running and stream is not None and not stream.active and self._monitor is not None:
            return _monitor_lost_message(self._monitor.name)
        return None

    def set_monitor(self, endpoint: Endpoint | None) -> None:
        """Agrega, cambia o quita (None) la salida de monitoreo sin interrumpir CABLE Input.

        Con el audio detenido sólo se recuerda para el próximo `start`. Si no se puede abrir,
        lanza `AudioEngineError` y queda sin monitor; el camino principal sigue intacto.
        """
        self._close_monitor()
        self._monitor = endpoint
        self._monitor_error = None
        if endpoint is None or not self._running:
            return
        try:
            self._open_monitor(endpoint)
        except Exception as exc:  # noqa: BLE001 - se informa con un mensaje claro
            self._monitor = None
            raise AudioEngineError(self._monitor_open_message(endpoint, exc)) from exc
        logger.info("Monitoreo activado en %s", endpoint.name)

    def _new_ring(self) -> RingBuffer:
        return RingBuffer(
            capacity=self._blocksize * (self._high_water_blocks + 2),
            target=self._blocksize * self._target_blocks,
            high_water=self._blocksize * self._high_water_blocks,
        )

    def _open_monitor(self, endpoint: Endpoint) -> None:
        """Abre el stream del monitor con su propio jitter buffer y lo suma a la tupla de rings."""
        import sounddevice as sd

        # Ring y buffer nuevos (se reservan aquí, en el hilo principal, no en el callback).
        ring = self._new_ring()
        scratch = np.zeros(self._blocksize * 4, dtype=np.float32)
        self._monitor_token += 1
        stream = sd.OutputStream(
            device=endpoint.index,
            channels=1,
            samplerate=self._sample_rate,
            blocksize=self._blocksize,
            dtype="float32",
            latency="low",
            callback=self._make_output_callback(ring, scratch),
            finished_callback=self._make_monitor_finished_callback(endpoint.name, self._monitor_token),
            extra_settings=self._extra_settings(endpoint),
        )
        try:
            stream.start()
        except BaseException:
            self._monitor_token += 1  # su finished_callback ya no cuenta
            try:
                stream.close()
            except Exception:  # noqa: BLE001 - al cerrar no importa el motivo
                logger.debug("Error al cerrar el monitor fallido", exc_info=True)
            raise
        self._monitor_stream = stream
        # Reemplazo atómico de la tupla: el callback empieza a escribir en el ring nuevo.
        self._rings = self._main_rings + (ring,)

    def _close_monitor(self) -> None:
        stream = self._monitor_stream
        if stream is None:
            return
        # Primero se saca el ring de la tupla (el callback deja de escribirle) y luego se cierra.
        self._rings = self._main_rings
        self._monitor_stream = None
        self._monitor_token += 1
        try:
            stream.stop()
            stream.close()
        except Exception:  # noqa: BLE001 - al cerrar no importa el motivo
            logger.debug("Error al cerrar el monitor", exc_info=True)

    def _monitor_open_message(self, endpoint: Endpoint, exc: BaseException) -> str:
        return (
            f"No se pudo abrir la salida de monitoreo '{endpoint.name}' ({type(exc).__name__}: {exc}). "
            f"El audio a Discord sigue funcionando; elige otra salida para escucharte."
        )

    def _make_monitor_finished_callback(self, device_name: str, token: int) -> Callable[[], None]:
        session = self._session

        def finished() -> None:
            # Sólo cuenta si este monitor sigue abierto (no fue un cierre pedido ni de otra sesión).
            if (self._running and self._monitor_error is None and session == self._session
                    and token == self._monitor_token):
                self._monitor_error = _monitor_lost_message(device_name)

        return finished

    # --- medidores (hilo principal, sin locks) ---------------------------------------------

    def read_levels_db(self) -> tuple[float, float]:
        """Picos de entrada y salida (dBFS) desde la última lectura; luego se reinician.

        Sin locks: el callback sólo sube los picos y aquí se leen y ponen a cero. Si ambos coinciden,
        a lo sumo un bloque cuenta en la lectura siguiente (irrelevante para un medidor).
        """
        level_in, self._in_peak = self._in_peak, 0.0
        level_out, self._out_peak = self._out_peak, 0.0
        return peak_to_db(level_in), peak_to_db(level_out)

    def __enter__(self) -> AudioEngine:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    # --- presets y bypass (hilo principal) ------------------------------------------------

    def set_chain(self, chain: EffectChain) -> None:
        """Cambia la cadena en caliente (crossfade de ~30 ms). Construye `chain` fuera del callback."""
        self._switcher.request(chain)

    def set_bypass(self, enabled: bool) -> None:
        """Bypass = voz normal; al quitarlo vuelve la última cadena elegida."""
        self._switcher.set_bypass(enabled)

    @property
    def bypass(self) -> bool:
        return self._switcher.bypass

    @property
    def failed_switches(self) -> int:
        """Cambios de preset/bypass abandonados porque la cadena nueva falló en el hilo de audio."""
        return self._switcher.failed_switches

    # --- estado ----------------------------------------------------------------------

    def latency_report(self) -> LatencyReport:
        """Latencia estimada usando la latencia real reportada por los streams abiertos."""
        input_latency = float(self._input_stream.latency) if self._input_stream is not None else 0.0
        output_latency = float(self._streams[0].latency) if len(self._streams) > 1 else 0.0
        return estimate_latency(
            input_latency, output_latency, self._blocksize, self._sample_rate,
            self._switcher.active_chain.latency_samples, ring_blocks=self._target_blocks,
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
        if len(mono):
            # Pico sin arrays temporales: max/min devuelven escalares.
            peak = float(max(mono.max(), -mono.min()))
            if peak > self._in_peak:
                self._in_peak = peak
        try:
            processed = self._switcher.process(mono)
        except Exception:  # noqa: BLE001 - nunca romper el hilo de audio; se cae a voz original
            self.callback_errors += 1
            processed = mono
        if len(processed):
            peak = float(max(processed.max(), -processed.min()))
            if peak > self._out_peak:
                self._out_peak = peak
        # Se lee la tupla una sola vez: el hilo principal puede reemplazarla mientras tanto.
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
        session = self._session

        def finished() -> None:
            # Si el stream termina sin que lo pidamos, casi siempre es un dispositivo desconectado.
            # Se conserva tras stop() para que el fallo inesperado siga visible. Un stream de una
            # sesión anterior que avisa tarde no afecta a la actual.
            if self._running and self._stream_error is None and session == self._session:
                self._stream_error = _interrupted_message(device_name)

        return finished

    @staticmethod
    def _extra_settings(endpoint: Endpoint) -> Any:
        if not endpoint.wasapi:
            return None
        import sounddevice as sd

        # auto_convert permite pedir 48 kHz/mono aunque el formato compartido del dispositivo difiera.
        return sd.WasapiSettings(auto_convert=True)
