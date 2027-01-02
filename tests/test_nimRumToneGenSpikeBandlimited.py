# Copyright (C) 2021-2027 AbtAudio AB
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# As a special exception, you may link this program with the nimRumLib
# shared libraries (libNimRumTx_ct.so, libNimRumRx_ct.so) provided by
# AbtAudio AB without those libraries being subject to the GPL-3.0.

"""Tests for the band-limited spike tone, and for not disturbing the plain one.

The band-limited spike exists to make the spike timing measurement well
conditioned. Three of its properties are load-bearing and a regression in any of
them would be silent — the signal would still look like a spike and still measure
*something*:

* the zero crossing must not move, or the static offset the measurement reports
  changes and every stored reference becomes wrong;
* the sign change must stay clean over the 10 samples either side that the
  detector's "middle of square" check inspects, or the detector rejects buffers;
* the crossing must survive sub-sample interpolation without a phase-dependent
  ripple, which is the whole point of the variant.

The plain spike is also pinned, because its value is that it has not changed.
"""

import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nimRum.tonegen.nimRumToneGen import (  # noqa: E402
    SPIKE_BANDLIMIT_HZ,
    get_spike,
    get_spike_bandlimited,
)

SAMPLE_RATE = 48000
PULSE_FREQ = 500.0
US_PER_SAMPLE = 1e6 / SAMPLE_RATE


def _crossing(signal: np.ndarray) -> float:
    """Zero-crossing index, by the same 2-point interpolation the detector uses."""
    idx = int(np.argmax(np.diff(signal)))
    while signal[idx] > 0:
        idx -= 1
    y0, y1 = float(signal[idx]), float(signal[idx + 1])
    return idx + (-y0 / (y1 - y0))


def _frac_shift(signal: np.ndarray, samples: float) -> np.ndarray:
    """Exact sub-sample shift by a linear phase ramp."""
    spec = np.fft.rfft(signal)
    k = np.fft.rfftfreq(signal.size, d=1.0 / signal.size)
    return np.fft.irfft(spec * np.exp(-2j * np.pi * k * samples / signal.size),
                        n=signal.size)


def _ripple_us(signal: np.ndarray) -> float:
    """Peak-to-peak crossing error as the sample grid walks through one sample.

    This is the quantity the variant was added to reduce: a hard edge gives an
    interpolation error that depends on where the capturing clock's samples land,
    which appears in a two-device measurement as a slow oscillation rather than
    as noise.
    """
    offsets = np.arange(0.0, 1.0, 0.125)
    est = np.array([_crossing(_frac_shift(signal, o)) for o in offsets])
    ramp = np.polyval(np.polyfit(np.arange(est.size), est, 1), np.arange(est.size))
    dev = (est - ramp) * US_PER_SAMPLE
    return float(dev.max() - dev.min())


@pytest.fixture
def hard() -> np.ndarray:
    return get_spike(freq=PULSE_FREQ, sample_rate=SAMPLE_RATE,
                     volume=0.787).astype(float)


@pytest.fixture
def limited() -> np.ndarray:
    return get_spike_bandlimited(freq=PULSE_FREQ, sample_rate=SAMPLE_RATE,
                                 volume=0.787).astype(float)


def test_plain_spike_is_still_a_hard_square(hard):
    """The plain spike must stay bit-exact in shape: existing results depend on it."""
    half = SAMPLE_RATE // int(2 * PULSE_FREQ)
    assert hard.size == 2 * half
    assert np.all(hard[:half] == hard[0])
    assert np.all(hard[half:] == hard[-1])
    assert hard[0] < 0 < hard[-1]


def test_same_length_and_peak(hard, limited):
    """Band-limiting must not change the length or the level it is measured at."""
    assert limited.size == hard.size
    assert np.abs(limited).max() == pytest.approx(np.abs(hard).max(), rel=1e-9)


def test_crossing_does_not_move(hard, limited):
    """A shifted crossing would silently change every reported static offset."""
    moved_us = (_crossing(limited) - _crossing(hard)) * US_PER_SAMPLE
    assert abs(moved_us) < 1e-3, f"crossing moved {moved_us:+.6f} us"


def test_sign_window_the_detector_requires(limited):
    """nimRumMeasSpikes strictSquare needs 10 correctly-signed samples each side."""
    idx = int(np.argmax(np.diff(limited)))
    while limited[idx] > 0:
        idx -= 1
    assert np.all(limited[idx - 10:idx] < 0)
    assert np.all(limited[idx + 1:idx + 11] >= 0)


def test_ripple_is_much_smaller_than_the_hard_edge(hard, limited):
    """The reason the variant exists. Hard gives ~2.1 us, band-limited ~0.05."""
    hard_ripple = _ripple_us(hard)
    limited_ripple = _ripple_us(limited)
    assert hard_ripple > 1.0, f"hard edge unexpectedly clean ({hard_ripple:.3f} us)"
    assert limited_ripple < 0.15, f"band-limited ripple {limited_ripple:.3f} us"
    assert hard_ripple / limited_ripple > 10.0


def test_cutoff_too_low_for_the_pulse_is_rejected():
    """A transition wider than the pulse half-width is not a clean sign change.

    Failing loudly matters: the signal would still look plausible and still be
    detected, but the two halves would bleed together and the crossing would be
    shaped by the pulse ends rather than by the edge.
    """
    with pytest.raises(ValueError, match="does not fit"):
        get_spike_bandlimited(freq=PULSE_FREQ, sample_rate=SAMPLE_RATE,
                              cutoff_hz=400.0)


def test_default_cutoff_is_usable_at_the_production_pulse_width():
    """The shipped default must not raise for the pulse width actually used."""
    out = get_spike_bandlimited(freq=PULSE_FREQ, sample_rate=SAMPLE_RATE,
                                cutoff_hz=SPIKE_BANDLIMIT_HZ)
    assert out.size == SAMPLE_RATE // int(PULSE_FREQ)
