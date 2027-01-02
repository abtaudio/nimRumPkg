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

"""The mic calibration file lists the mic's own response, which is subtracted."""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nimRum.calibration.nimRumMicCalibration import (  # noqa: E402
    apply_mic_correction,
    load_mic_calibration,
)


def test_a_hot_mic_reading_is_lowered(tmp_path):
    # Arrange: a mic that reads 3 dB hot at 10 kHz and flat at 1 kHz, in the
    # miniDSP/REW file format (quoted header, frequency and dB per line).
    cal = tmp_path / "umik.txt"
    cal.write_text('"Sens Factor =-1.0dB, SERNO: 0000000"\n1000\t0.0\n10000\t3.0\n')
    mic_f, mic_db = load_mic_calibration(str(cal))
    freqs = np.array([1000.0, 10000.0])
    measured = np.array([80.0, 80.0])

    # Act
    corrected = apply_mic_correction(freqs, measured, mic_f, mic_db)

    # Assert: the true level at 10 kHz is 3 dB below what the mic reported.
    assert corrected[0] == 80.0
    assert corrected[1] == 77.0
