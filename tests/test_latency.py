"""Tests de la estimación de latencia de punta a punta."""

import pytest

from voicemod.audio_engine import estimate_latency


def test_estimate_latency_sums_every_stage() -> None:
    report = estimate_latency(
        input_latency_s=0.010, output_latency_s=0.012, blocksize=256,
        sample_rate=48000, effect_latency_samples=720,
    )
    assert report.input_ms == pytest.approx(10.0)
    assert report.output_ms == pytest.approx(12.0)
    assert report.block_ms == pytest.approx(256 / 48)
    assert report.ring_ms == pytest.approx(256 / 48)
    assert report.effect_ms == pytest.approx(15.0)
    assert report.total_ms == pytest.approx(10 + 12 + 2 * 256 / 48 + 15)
    assert "total" in report.describe()


def test_latency_description_is_encodable_in_windows_console() -> None:
    report = estimate_latency(0.02, 0.02, 256, 48000, 768, ring_blocks=2)
    assert report.ring_ms == pytest.approx(2 * 256 / 48)
    report.describe().encode("cp1252")  # no debe lanzar UnicodeEncodeError
