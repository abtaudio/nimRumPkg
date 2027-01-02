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

"""Tests for nimRumMeasJitter: the estimators against closed-form cases."""

import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nimRum.meas import nimRumMeasJitter as p3_tdev  # noqa: E402


def test_tdev_white_noise_is_sigma_over_sqrt_n() -> None:
    rng = np.random.default_rng(1)
    x = rng.normal(0.0, 10.0, 200_000)
    for n in (1, 4, 16, 64):
        got, used = p3_tdev.tdev(x, n)
        assert used > 1000
        assert abs(got - 10.0 / np.sqrt(n)) / (10.0 / np.sqrt(n)) < 0.05


def test_tdev_ignores_offset_and_ramp() -> None:
    x = 300.0 + 0.5 * np.arange(10_000)
    got, _ = p3_tdev.tdev(x, 10)
    assert got < 1e-9


def test_tdev_tolerates_gaps() -> None:
    rng = np.random.default_rng(2)
    x = rng.normal(0.0, 1.0, 50_000)
    full, used_full = p3_tdev.tdev(x, 50)
    x[::300] = np.nan          # a hole in every 300 samples, like the gating
    gapped, used_gap = p3_tdev.tdev(x, 50)
    assert used_gap == used_full
    assert abs(gapped - full) / full < 0.05


def test_tdev_rejects_blocks_mostly_missing() -> None:
    x = np.zeros(3000)
    x[1000:1190] = np.nan
    x[1095] = 1e6              # every 100-block holding it is < 50 % covered
    got, _ = p3_tdev.tdev(x, 100)
    assert got < 1.0


def test_mtie_of_ramp_is_slope_times_window() -> None:
    x = 2.0 * np.arange(1000, dtype=float)
    got = p3_tdev.mtie(x, [2, 10, 100, 333])
    for w, v in got.items():
        assert v == 2.0 * (w - 1)


def test_mtie_finds_a_single_step() -> None:
    x = np.zeros(1000)
    x[600:] = 80.0
    got = p3_tdev.mtie(x, [5, 50])
    assert got[5] == 80.0 and got[50] == 80.0


def test_window_percentile_ignores_one_event() -> None:
    x = np.zeros(10_000)
    x[5000] = 400.0
    assert p3_tdev.mtie(x, [100])[100] == 400.0
    assert p3_tdev.mtie(x, [100], 95.0)[100] == 0.0


def test_mtie_is_non_decreasing_across_gaps() -> None:
    rng = np.random.default_rng(3)
    x = np.cumsum(rng.normal(0.0, 1.0, 5000))
    x[::97] = np.nan
    ws = [2, 5, 10, 50, 100, 500, 1000]
    got = p3_tdev.mtie(x, ws)
    vals = [got[w] for w in ws]
    assert all(b >= a for a, b in zip(vals, vals[1:]))


def test_grid_bins_on_spike_interval_and_leaves_gaps() -> None:
    t = 1.002 * np.array([0, 1, 2, 3, 7, 8], dtype=float)
    v = np.array([1.0, 2.0, 3.0, 4.0, 8.0, 9.0])
    grid, tau0 = p3_tdev.to_grid(t, v)
    assert abs(tau0 - 1.002) < 1e-9
    assert grid.size == 9
    assert np.isnan(grid[4:7]).all()
    assert grid[7] == 8.0


def test_grid_does_not_drift_over_a_day() -> None:
    t = 1.0021 * np.arange(86_400, dtype=float)
    grid, _ = p3_tdev.to_grid(t, np.ones_like(t))
    assert np.isfinite(grid).all() and grid.size == t.size


def test_analyse_returns_one_value_per_tau() -> None:
    rng = np.random.default_rng(4)
    t = np.arange(3000, dtype=float)
    r = p3_tdev.analyse(t, rng.normal(0.0, 1.0, t.size))
    assert len(r["tau_s"]) == len(r["tdev"]) == len(r["mtie"]) == len(r["pp95"])
    assert r["samples"] == 3000


def test_tau_ladder() -> None:
    assert p3_tdev.tau_ladder(120) == [1, 2, 5, 10, 20, 50, 100]
