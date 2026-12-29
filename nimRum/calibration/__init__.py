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

"""nimRum calibration module.

Provides speaker measurement and auto-EQ fitting using UMIK-1.
"""

from nimRum.calibration.nimRumCalibrationDeploy import (
    compute_vol_adjustments,
    compute_vol_adjustments_detailed,
    deploy_calibration_profile,
    deploy_levels_to_tx_config,
    find_tx_config_path,
)
from nimRum.calibration.nimRumCalibrationEngine import (
    CalibrationEngine,
    MeasurementResult,
    TransferFunction,
)
from nimRum.calibration.nimRumCalibrationProfile import (
    CalibrationProfile,
    EQBand,
)

__all__ = [
    'CalibrationEngine',
    'CalibrationProfile',
    'EQBand',
    'MeasurementResult',
    'TransferFunction',
    'compute_vol_adjustments',
    'compute_vol_adjustments_detailed',
    'deploy_calibration_profile',
    'deploy_levels_to_tx_config',
    'find_tx_config_path',
]
