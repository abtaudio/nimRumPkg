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

"""Tests for the WebUI latency history (nimRum.tx_webui.latency_history)."""

from nimRum.tx_webui.latency_history import DAY_S, HOUR_S, LatencyHistory, floor_us


def _status(**clients: dict) -> dict:
    return {"clients": [dict(name=n, **v) for n, v in clients.items()]}


def _rx(fills: int = 0, net: int = 10000, loop: int = 8000, thr: int = 21,
        status: int = 2, full: bool = True, gen: int = 1) -> dict:
    return {"haltedFillCnt": fills, "nqRecLatency": net, "rxLoopMaxUs": loop,
            "silenceThrMs": thr, "status": status, "coFiltersFull": full,
            "initGeneration": gen}


def test_floor_takes_the_larger_reserve():
    assert floor_us(8000, 21000, 10000) == 31000
    assert floor_us(15000, 14000, 10000) == 40000


def test_gaps_are_counted_as_counter_deltas():
    h = LatencyHistory()
    h.observe(_status(a=_rx(fills=5)), now=1000)
    h.observe(_status(a=_rx(fills=8)), now=1010)
    assert h.summary(now=1010)["clients"]["a"]["h1"]["fills"] == 3


def test_tx_restart_disarms_until_locked_again():
    h = LatencyHistory()
    h.observe(_status(a=_rx(fills=50)), now=1000)
    # TX restarted: counter went down, RX collecting and filling silence on purpose.
    h.observe(_status(a=_rx(fills=2, status=-1, full=False)), now=1010)
    h.observe(_status(a=_rx(fills=9, status=0, full=False)), now=1020)
    h.observe(_status(a=_rx(fills=9, status=1, full=False)), now=1030)  # Locked: armed
    h.observe(_status(a=_rx(fills=11, status=0)), now=1040)  # later lock loss counts
    assert h.summary(now=1040)["clients"]["a"]["h1"]["fills"] == 2


def test_start_up_values_are_left_out():
    h = LatencyHistory()
    h.observe(_status(a=_rx(loop=40000, net=60000, status=0, full=False)), now=10)
    h.observe(_status(a=_rx(loop=8000, net=9000)), now=20)
    s = h.summary(now=20)["clients"]["a"]["h1"]
    assert s["loopMaxUs"] == 8000
    assert s["netMaxUs"] == 9000


def test_rx_reinit_disarms():
    h = LatencyHistory()
    h.observe(_status(a=_rx(fills=3)), now=10)
    h.observe(_status(a=_rx(fills=8, gen=2, status=-1, full=False)), now=20)
    h.observe(_status(a=_rx(fills=8, gen=2)), now=30)
    assert h.summary(now=30)["clients"]["a"]["h1"]["fills"] == 0


def test_hour_window_forgets_but_day_window_keeps():
    h = LatencyHistory()
    h.observe(_status(a=_rx(fills=0, net=60000)), now=0)
    h.observe(_status(a=_rx(fills=4, net=60000)), now=10)
    later = 2 * HOUR_S
    h.observe(_status(a=_rx(fills=4, net=9000)), now=later)
    s = h.summary(now=later)["clients"]["a"]
    assert s["h1"]["fills"] == 0
    assert s["h1"]["netMaxUs"] == 9000
    assert s["h24"]["fills"] == 4
    assert s["h24"]["netMaxUs"] == 60000


def test_day_window_drops_old_buckets():
    h = LatencyHistory()
    h.observe(_status(a=_rx(net=60000)), now=0)
    h.observe(_status(a=_rx(net=9000)), now=DAY_S + 120)
    assert h.summary(now=DAY_S + 120)["clients"]["a"]["h24"]["netMaxUs"] == 9000


def test_fleet_is_limited_by_the_worst_receiver_and_names_the_term():
    h = LatencyHistory()
    h.observe(_status(fast=_rx(net=10000, loop=11000, thr=14),
                      pi=_rx(net=40000, loop=8000, thr=21)), now=100)
    f = h.summary(now=100)["fleet"]
    assert f["limitedBy"] == "pi"
    assert f["term"] == "network"
    assert f["floorUs"] == 61000


def test_paused_and_stale_receivers_do_not_set_the_fleet_floor():
    h = LatencyHistory()
    h.observe(_status(old=_rx(net=90000)), now=100)
    h.observe(_status(new=_rx(net=10000), gone=dict(_rx(net=99000), paused=1)), now=200)
    f = h.summary(now=200)["fleet"]
    assert f["limitedBy"] == "new"


def test_unarmed_receiver_reports_no_coverage_and_no_fleet_floor():
    h = LatencyHistory()
    h.observe(_status(a=_rx(net=90000, status=0, full=False), b=_rx(net=9000)), now=10)
    s = h.summary(now=10)
    assert s["clients"]["a"]["h24"]["coveredS"] == 0
    assert s["clients"]["a"]["armed"] is False
    assert s["fleet"]["limitedBy"] == "b"


def test_locked_is_enough_to_arm():
    h = LatencyHistory()
    h.observe(_status(a=_rx(status=1, full=False, net=12000)), now=10)
    assert h.summary(now=10)["clients"]["a"]["armed"] is True


def test_hard_adjustments_leave_out_start_up():
    h = LatencyHistory()
    h.observe(_status(a=dict(_rx(status=-1, full=False), addCnt=1, remCnt=0)), now=10)
    h.observe(_status(a=dict(_rx(status=1), addCnt=3, remCnt=1)), now=20)  # armed here
    h.observe(_status(a=dict(_rx(status=2), addCnt=4, remCnt=3)), now=30)
    s = h.summary(now=30)["clients"]["a"]["h1"]
    assert (s["adds"], s["rems"]) == (1, 2)
