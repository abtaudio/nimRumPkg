# Copyright (C) 2021-2026 AbtAudio AB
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

"""
nimRumToneGen — Signal generation functions for test tones.

Generates sinus, chirp, spike, and silence waveforms as numpy int32 arrays
suitable for the nimRumAudioSource packet protocol (32-bit samples).
"""

import numpy as np

# Maximum amplitude for 32-bit signed audio (with safety margin)
_AMPLITUDE_MAX_32BIT = (2**31) - 2

# Edge bandwidth for the 'spikes_bandlimited' mode. 4 kHz gives about 45x less
# crossing-estimate ripple than the hard pulse while keeping the transition
# comfortably inside a 500 Hz pulse half-width; see get_spike_bandlimited.
SPIKE_BANDLIMIT_HZ = 4000.0


def get_sinus(
    freq: float = 1000.0,
    duration_s: float = 1.0,
    sample_rate: int = 48000,
    volume: float = 1.0,
) -> np.ndarray:
    """Generate a sine wave as int32 samples.

    Produces an integer number of periods so the signal loops cleanly.

    Args:
        freq: Frequency in Hz.
        duration_s: Approximate duration in seconds.
        sample_rate: Sample rate in Hz.
        volume: Volume fraction (0.0 to 1.0).

    Returns:
        Numpy int32 array of audio samples.
    """
    amp = int(round(_AMPLITUDE_MAX_32BIT * _clamp_volume(volume)))
    samples_per_period = float(sample_rate) / float(freq)
    total_periods = int(round(freq * duration_s))
    total_samples = int(round(samples_per_period * total_periods))

    t = np.arange(0, total_samples)
    val = amp * np.sin(2.0 * np.pi * t * freq / sample_rate)

    # Dither: randomly round up/down to hide quantization artifacts
    noise = np.random.random(total_samples)
    return np.rint(noise + val).astype(np.int32)


def get_chirp(
    freq_start: float = 20.0,
    freq_stop: float = 20000.0,
    duration_s: float = 60.0,
    sample_rate: int = 48000,
    volume: float = 1.0,
) -> np.ndarray:
    """Generate a logarithmic chirp sweep as int32 samples.

    Uses the Farina exponential swept sine formula for correct energy
    distribution across frequencies (equal energy per octave).

    Args:
        freq_start: Start frequency in Hz.
        freq_stop: End frequency in Hz.
        duration_s: Duration in seconds.
        sample_rate: Sample rate in Hz.
        volume: Volume fraction (0.0 to 1.0).

    Returns:
        Numpy int32 array of audio samples.
    """
    amp = int(round(_AMPLITUDE_MAX_32BIT * _clamp_volume(volume)))
    total_samples = int(round(sample_rate * duration_s))

    t = np.linspace(0.0, duration_s, total_samples)
    L = duration_s / np.log(freq_stop / freq_start)

    # Farina log sweep: phase = 2*pi*f1*L * (exp(t/L) - 1)
    phi = 2.0 * np.pi * freq_start * L * (np.exp(t / L) - 1.0)
    raw = np.sin(phi) * amp

    noise = np.random.random(total_samples)
    return np.rint(noise + raw).astype(np.int32)


def get_spike(
    freq: float = 1000.0,
    sample_rate: int = 48000,
    volume: float = 1.0,
) -> np.ndarray:
    """Generate a single bipolar spike (one half-cycle low, one half-cycle high).

    Args:
        freq: Frequency that determines pulse width in Hz.
        sample_rate: Sample rate in Hz.
        volume: Volume fraction (0.0 to 1.0).

    Returns:
        Numpy int32 array of audio samples.
    """
    amp = int(round(_AMPLITUDE_MAX_32BIT * _clamp_volume(volume)))
    half_width = int(sample_rate / (2 * freq))

    low = np.full(half_width, -amp, dtype=np.int32)
    high = np.full(half_width, amp, dtype=np.int32)
    return np.concatenate([low, high])


def get_spike_bandlimited(
    freq: float = 1000.0,
    sample_rate: int = 48000,
    volume: float = 1.0,
    cutoff_hz: float = 4000.0,
) -> np.ndarray:
    """Generate a bipolar spike whose edge is band-limited before transmission.

    Same shape and timing as get_spike, but the instantaneous transition is
    replaced by one that is band-limited to cutoff_hz. The zero crossing stays in
    exactly the same place.

    Why this variant exists. A measurement that recovers the crossing time by
    interpolating between the two captured samples either side of zero assumes the
    waveform is a straight line between them. A hard step is not: a DAC
    reconstructs it as a steep, ringing curve, so the straight-line estimate
    misses by an amount that depends on where the capturing clock's samples
    happen to land relative to the edge. That error is periodic in sub-sample
    phase, so as two independent devices drift it appears as a slow oscillation
    in their measured difference rather than as obvious noise.

    Band-limiting the edge makes the waveform nearly straight across one sample
    interval, which is the assumption the interpolation already makes. The
    crossing-estimate ripple across one sample of grid offset is about 2.1 us for
    the hard pulse, 0.19 us at an 8 kHz cutoff and 0.046 us at 4 kHz.

    get_spike is deliberately left untouched: existing measurements were taken
    with it, so changing it would silently break comparability.

    Args:
        freq: Frequency that determines pulse width in Hz, as for get_spike.
        sample_rate: Sample rate in Hz.
        volume: Volume fraction (0.0 to 1.0).
        cutoff_hz: Edge bandwidth. Lower gives a better-conditioned edge but a
            wider transition, which must stay well inside the pulse half-width.

    Returns:
        Numpy int32 array of audio samples, same length as get_spike.

    Raises:
        ValueError: If the transition would not fit inside the pulse half-width.
    """
    amp = int(round(_AMPLITUDE_MAX_32BIT * _clamp_volume(volume)))
    half_width = int(sample_rate / (2 * freq))

    # Windowed-sinc low-pass, symmetric and odd-length so the phase is exactly
    # linear and the group delay is an integer number of samples. A fractional
    # delay here would move the crossing and so change the static offset the
    # measurement reports, which is the one thing this must not do.
    taps = int(4 * sample_rate / cutoff_hz) | 1
    n = np.arange(taps) - (taps - 1) // 2
    kernel = np.sinc(2.0 * cutoff_hz * n / sample_rate) * np.hanning(taps)
    kernel /= kernel.sum()

    # The transition must be contained by the pulse, or the two halves bleed into
    # each other and the edge is no longer a clean sign change.
    if taps // 2 >= half_width:
        raise ValueError(
            f"cutoff_hz={cutoff_hz} needs {taps // 2} samples of transition, "
            f"which does not fit in a {half_width}-sample pulse half-width; "
            f"raise cutoff_hz or lower freq"
        )

    # Pad with silence so the convolution has somewhere to ring into, filter,
    # then take back exactly the original span. 'same' keeps the centre aligned.
    pad = taps
    raw = np.concatenate([
        np.zeros(pad),
        np.full(half_width, -1.0),
        np.full(half_width, +1.0),
        np.zeros(pad),
    ])
    filtered = np.convolve(raw, kernel, mode="same")[pad:pad + 2 * half_width]

    # Rescale so the pulse still peaks at the requested volume. Band-limiting
    # lowers the peak, and leaving that uncompensated would quietly change the
    # level every measurement is set up against.
    peak = np.abs(filtered).max()
    if peak > 0:
        filtered = filtered / peak
    return np.rint(filtered * amp).astype(np.int32)


def get_silence(
    duration_s: float = 1.0,
    sample_rate: int = 48000,
) -> np.ndarray:
    """Generate silence as int32 samples.

    Args:
        duration_s: Duration in seconds.
        sample_rate: Sample rate in Hz.

    Returns:
        Numpy int32 array of zeros.
    """
    total_samples = int(round(sample_rate * duration_s))
    return np.zeros(total_samples, dtype=np.int32)


def _clamp_volume(volume: float) -> float:
    """Clamp volume to [0.0, 1.0] range."""
    return max(0.0, min(1.0, volume))
