#!/usr/bin/env python3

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

"""Timing error per timescale: TDEV and MTIE of a pair-offset series.

The spike measurement produces one pair offset per spike. Its spread alone does
not say whether the error is fast noise or slow wander, and those have different
causes and different fixes. Two standard views answer that, both plotted against
the averaging time / window length tau:

* TDEV (ITU-T G.810 time deviation): rms error left after averaging over tau.
  White noise falls as 1/sqrt(tau); wander stays flat or rises. Variation
  faster than the spike rate is aliased into the shortest tau, it does not
  vanish.
* MTIE: the largest peak-to-peak excursion inside any window of length tau.
  One event sets it for every longer tau, so the p95 of the per-window
  peak-to-peak is reported next to it. This is the view to hold against a
  budget: +-50 us around a fixed offset is 100 us peak-to-peak.

Neither view sees the static offset, only the movement around it.

Series are placed on a regular grid with gaps left as NaN. Gaps are never
interpolated: interpolating onto a grid low-passes every sample, not only the
missing ones.

Written for Python 3.9 / numpy 1.19, which the measurement machine runs.
"""

import os

import numpy as np

BUDGET_PP_US = 100.0          # +-50 us budget expressed peak-to-peak
TDEV_MIN_COVERAGE = 0.5       # a TDEV block counts if this share of it is finite


def to_grid(times_s: np.ndarray, vals: np.ndarray) -> tuple:
    """Place samples on a grid of the spike interval; empty bins are NaN.

    times_s are sample-accurate spike times, so the interval is estimated from
    the median spacing and then refined over the whole span, which keeps the
    bin index from drifting over a day. Two samples landing in one bin are
    averaged.

    Returns (grid, tau0_s).
    """
    if times_s.size < 3:
        raise ValueError("need at least 3 samples")
    span = float(times_s[-1] - times_s[0])
    tau0 = float(np.median(np.diff(times_s)))
    if tau0 <= 0.0:
        raise ValueError("spike times are not increasing")
    tau0 = span / max(1.0, np.round(span / tau0))
    idx = np.round((times_s - times_s[0]) / tau0).astype(int)
    grid = np.full(idx[-1] + 1, np.nan)
    sums = np.bincount(idx, weights=vals, minlength=grid.size)
    counts = np.bincount(idx, minlength=grid.size)
    have = counts > 0
    grid[have] = sums[have] / counts[have]
    return grid, tau0


def tdev(x: np.ndarray, n: int) -> tuple:
    """TDEV at n grid steps on a NaN-gapped grid.

    Block-mean form TVAR = <(m3 - 2 m2 + m1)^2> / 6, with m1..m3 the means of
    three adjacent n-step blocks. A block counts if at least TDEV_MIN_COVERAGE
    of it is finite, so recurring short holes do not wipe out every long-tau
    term. With no gaps this is the exact ITU-T definition, and for white noise
    TDEV(n) = sigma / sqrt(n).

    Returns (TDEV, number of terms used).
    """
    if n < 1 or x.size < 3 * n:
        return np.nan, 0
    fin = np.isfinite(x)
    cs = np.concatenate(([0.0], np.cumsum(np.where(fin, x, 0.0))))
    cn = np.concatenate(([0], np.cumsum(fin)))
    cnt = cn[n:] - cn[:-n]
    with np.errstate(invalid="ignore", divide="ignore"):
        m = (cs[n:] - cs[:-n]) / cnt
    m[cnt < TDEV_MIN_COVERAGE * n] = np.nan
    d = m[2 * n:] - 2.0 * m[n:-n] + m[:-2 * n]
    ok = np.isfinite(d)
    if not ok.any():
        return np.nan, 0
    return float(np.sqrt(np.mean(d[ok] ** 2) / 6.0)), int(ok.sum())


def _sparse_tables(x: np.ndarray) -> tuple:
    """Range-max / range-min tables over powers of two, ignoring NaN."""
    mx, mn = [x.copy()], [x.copy()]
    k = 1
    while 2 * k <= x.size:
        a, b = mx[-1], mn[-1]
        mx.append(np.fmax(a[:-k], a[k:]))
        mn.append(np.fmin(b[:-k], b[k:]))
        k *= 2
    return mx, mn


def mtie(x: np.ndarray, windows: list, pct: float = 100.0) -> dict:
    """Peak-to-peak over every window of w grid steps holding >= 2 samples.

    pct 100 is MTIE, the worst window. A lower pct returns that percentile of
    the per-window peak-to-peak: how big a typical bad window is, without one
    event setting every longer tau. Gaps are ignored rather than disqualifying
    a window, which keeps MTIE non-decreasing in w as its definition requires.
    """
    mx, mn = _sparse_tables(x)
    fin = np.concatenate(([0], np.cumsum(np.isfinite(x))))
    out = {}
    for w in windows:
        if w < 2 or w > x.size:
            out[w] = np.nan
            continue
        lvl = int(np.floor(np.log2(w)))
        span = 1 << lvl
        hi = np.fmax(mx[lvl][: x.size - w + 1], mx[lvl][w - span: x.size - span + 1])
        lo = np.fmin(mn[lvl][: x.size - w + 1], mn[lvl][w - span: x.size - span + 1])
        good = (fin[w:] - fin[:-w]) >= 2
        pp = (hi - lo)[good]
        out[w] = float(np.percentile(pp, pct)) if pp.size else np.nan
    return out


def tau_ladder(n_max: int) -> list:
    """1-2-5 ladder of grid steps up to n_max."""
    out, base = [], 1
    while base <= n_max:
        out += [m * base for m in (1, 2, 5) if m * base <= n_max]
        base *= 10
    return out


def analyse(times_s: np.ndarray, vals: np.ndarray) -> dict:
    """TDEV, MTIE and p95 peak-to-peak on the 1-2-5 ladder up to a third of the record."""
    grid, tau0 = to_grid(times_s, vals)
    ns = tau_ladder(grid.size // 3)
    return {
        "tau_s": [n * tau0 for n in ns],
        "tdev": [tdev(grid, n)[0] for n in ns],
        "mtie": [v for _, v in sorted(mtie(grid, ns).items())],
        "pp95": [v for _, v in sorted(mtie(grid, ns, 95.0).items())],
        "samples": int(np.isfinite(vals).sum()),
        "span_s": float(times_s[-1] - times_s[0]),
    }


def plot(path: str, results: list, title: str) -> None:
    """Write a two-panel log-log figure, one curve per (label, analyse() result).

    Written to a temporary name and renamed, so a reader never fetches a
    half-written file. The format follows the file extension.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (a1, a2) = plt.subplots(1, 2, figsize=(11, 4.2))
    for i, (label, r) in enumerate(results):
        color = "C{}".format(i)
        a1.loglog(r["tau_s"], r["tdev"], "o-", color=color, label=label)
        a2.loglog(r["tau_s"], r["pp95"], "s-", color=color, label=label + ", p95")
        a2.loglog(r["tau_s"], r["mtie"], ":", color=color, label=label + ", worst")
    a2.axhline(BUDGET_PP_US, color="r", ls="--", label="+-50 us budget (100 us p-p)")
    a1.set_title("TDEV (rms error after averaging over tau)")
    a2.set_title("Peak-to-peak within tau")
    for ax in (a1, a2):
        ax.set_xlabel("tau [s]")
        ax.set_ylabel("us")
        ax.grid(True, which="both", alpha=0.3)
        ax.legend(loc="best", fontsize=7)
    fig.suptitle(title)
    fig.tight_layout()
    root, ext = os.path.splitext(path)
    tmp = root + ".tmp" + ext
    fig.savefig(tmp, dpi=110)
    plt.close(fig)
    os.replace(tmp, path)
