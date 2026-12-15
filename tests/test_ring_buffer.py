"""Tests del ring buffer que conecta el callback de entrada con cada salida."""

import threading

import numpy as np

from voicemod.audio_engine import RingBuffer


def test_read_returns_written_samples_in_order() -> None:
    ring = RingBuffer(capacity=8)
    ring.write(np.array([1, 2, 3], dtype=np.float32))
    ring.write(np.array([4, 5], dtype=np.float32))
    out = np.zeros(4, dtype=np.float32)
    assert ring.read_into(out) == 4
    assert out.tolist() == [1, 2, 3, 4]
    assert ring.available == 1


def test_underflow_fills_with_silence() -> None:
    ring = RingBuffer(capacity=8)
    ring.write(np.array([7, 8], dtype=np.float32))
    out = np.full(5, 9.0, dtype=np.float32)
    assert ring.read_into(out) == 2
    assert out.tolist() == [7, 8, 0, 0, 0]
    assert ring.underruns == 1


def test_overflow_drops_oldest_samples() -> None:
    ring = RingBuffer(capacity=4)
    ring.write(np.array([1, 2, 3], dtype=np.float32))
    ring.write(np.array([4, 5, 6], dtype=np.float32))
    out = np.zeros(4, dtype=np.float32)
    assert ring.read_into(out) == 4
    assert out.tolist() == [3, 4, 5, 6]
    assert ring.overruns == 1


def test_priming_outputs_silence_until_target_level() -> None:
    ring = RingBuffer(capacity=16, target=4)
    out = np.full(2, 9.0, dtype=np.float32)
    ring.write(np.array([1, 2, 3], dtype=np.float32))
    assert ring.read_into(out) == 0
    assert out.tolist() == [0, 0]
    assert ring.available == 3  # no consume mientras se llena
    ring.write(np.array([4], dtype=np.float32))
    assert ring.read_into(out) == 2
    assert out.tolist() == [1, 2]
    assert ring.underruns == 0


def test_underrun_reprimes_before_playing_again() -> None:
    ring = RingBuffer(capacity=16, target=2)
    out = np.zeros(2, dtype=np.float32)
    ring.write(np.array([1, 2, 3], dtype=np.float32))
    ring.read_into(out)
    assert ring.read_into(out) == 1  # queda 1 muestra: underrun
    assert out.tolist() == [3, 0]
    assert ring.underruns == 1
    ring.write(np.array([5], dtype=np.float32))
    assert ring.read_into(out) == 0  # vuelve a esperar el nivel objetivo
    ring.write(np.array([6], dtype=np.float32))
    assert ring.read_into(out) == 2
    assert out.tolist() == [5, 6]


def test_high_water_trims_back_to_target() -> None:
    ring = RingBuffer(capacity=16, target=2, high_water=6)
    ring.write(np.arange(1, 8, dtype=np.float32))  # 7 > 6: recorta a las 2 más nuevas
    assert ring.available == 2
    assert ring.overruns == 1
    out = np.zeros(2, dtype=np.float32)
    assert ring.read_into(out) == 2
    assert out.tolist() == [6, 7]


def test_concurrent_producer_consumer_never_corrupts_chunks() -> None:
    # Productor y consumidor en hilos distintos (como los callbacks de PortAudio):
    # cada lectura debe ser una secuencia consecutiva y creciente respecto a la anterior.
    ring = RingBuffer(capacity=64, target=0, high_water=48)
    total = 200_000  # float32 representa exactos los enteros hasta 2**24
    done = threading.Event()
    errors: list[str] = []

    def producer() -> None:
        rng = np.random.default_rng(1)
        start = 0
        while start < total:
            size = int(rng.integers(1, 40))
            ring.write(np.arange(start, min(start + size, total), dtype=np.float32))
            start += size
        done.set()

    def consumer() -> None:
        out = np.zeros(16, dtype=np.float32)
        last = -1.0
        while not (done.is_set() and ring.available == 0):
            n = ring.read_into(out)
            if n == 0:
                continue
            chunk = out[:n]
            if n > 1 and not np.all(np.diff(chunk) == 1.0):
                errors.append(f"chunk no consecutivo: {chunk.tolist()}")
                return
            if chunk[0] <= last:
                errors.append(f"retroceso: {last} -> {chunk[0]}")
                return
            last = float(chunk[-1])

    threads = [threading.Thread(target=producer), threading.Thread(target=consumer)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)
    assert errors == []


def test_wraparound_keeps_continuity() -> None:
    ring = RingBuffer(capacity=4)
    out = np.zeros(3, dtype=np.float32)
    for start in range(0, 30, 3):
        ring.write(np.arange(start, start + 3, dtype=np.float32))
        ring.read_into(out)
        assert out.tolist() == [start, start + 1, start + 2]


def test_reset_empties_buffer_counters_and_restarts_priming() -> None:
    ring = RingBuffer(capacity=8, target=2, high_water=6)
    out = np.zeros(4, dtype=np.float32)
    ring.write(np.array([1, 2, 3], dtype=np.float32))
    assert ring.read_into(out) == 3  # underrun
    ring.write(np.arange(1, 8, dtype=np.float32))  # high-water: overrun
    assert ring.overruns == 1 and ring.underruns == 1
    ring.reset()
    assert (ring.available, ring.underruns, ring.overruns) == (0, 0, 0)
    ring.write(np.array([9], dtype=np.float32))
    assert ring.read_into(out[:2]) == 0  # vuelve a esperar el nivel objetivo
