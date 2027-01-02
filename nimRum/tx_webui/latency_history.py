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

"""Per-receiver latency history for the WebUI's "Min possible latency".

The live figure (output reserve + network term) only reflects the last few
seconds, so it reads low: a network that is fine for an hour and bad for a
minute sets the latency a fleet actually needs. This module keeps one-minute
buckets per receiver for a day and reports:

- silence gaps (halted fills) in the last hour and day. This is the measured
  answer to "is latency_us too low", and needs no estimate at all;
- the worst network term and worst RX loop pass in the last hour and day, and
  the floor estimate built from them;
- which receiver and which term (device or network) limits the whole fleet,
  since every receiver shares one latency_us.

Start-up is left out. After a TX restart or an RX re-init a receiver
inserts silence on purpose while it collects, and its loop and network terms
are not steady state. So a receiver is ARMED only once it reports Locked (or
Locked+), and from then on everything counts whatever its
status does, until the next re-init (initGeneration changes) or TX restart (the
TX-accumulated gap counter goes down). Counting only while locked would skip
exactly the bad network minutes, which are when receivers lose lock.

History lives in memory and starts over when the WebUI restarts; the
``coveredS`` fields say how much of the window is real (armed time only).
"""

from __future__ import annotations

import collections
import time
from dataclasses import dataclass, field

BUCKET_S = 60
HOUR_S = 3600
DAY_S = 24 * HOUR_S
# A receiver not seen for this long no longer counts towards the fleet floor.
STALE_S = 30


@dataclass
class _Bucket:
    """One minute of one receiver."""

    start: float
    fills: int = 0
    adds: int = 0
    rems: int = 0
    net_max_us: int = 0
    loop_max_us: int = 0
    reserve_us: int = 0


@dataclass
class _Client:
    buckets: collections.deque = field(default_factory=collections.deque)
    fills_prev: int | None = None
    adds_prev: int = 0
    rems_prev: int = 0
    first_seen: float = 0.0
    last_seen: float = 0.0
    init_gen: int | None = None
    armed: bool = False


def floor_us(loop_max_us: int, reserve_us: int, net_us: int) -> int:
    """Output reserve plus network term, the same rule as the live figure.

    The reserve is the larger of twice the worst loop pass (the XRUN floor)
    and the silence-injection threshold.
    """
    return max(2 * loop_max_us, reserve_us) + net_us


class LatencyHistory:
    """Collects TX status snapshots and summarises them per receiver."""

    def __init__(self) -> None:
        self._clients: dict[str, _Client] = {}

    def observe(self, status: dict, now: float | None = None) -> None:
        """Fold one TX status snapshot into the history."""
        now = time.time() if now is None else now
        for c in status.get("clients", []):
            name = c.get("name")
            if not name or c.get("paused"):
                continue
            cl = self._clients.setdefault(name, _Client())
            cl.last_seen = now
            self._add(cl, c, now)

    def _add(self, cl: _Client, c: dict, now: float) -> None:
        fills = int(c.get("haltedFillCnt", 0) or 0)
        gen = c.get("initGeneration")
        # TX accumulates the gap counter and starts it over when TX restarts, so a
        # decrease means TX restarted; an initGeneration change means the RX did.
        tx_restart = cl.fills_prev is not None and fills < cl.fills_prev
        rx_reinit = cl.init_gen is not None and gen != cl.init_gen
        delta = 0 if (cl.fills_prev is None or tx_restart) else fills - cl.fills_prev
        # Hard adjustments: the same TX-accumulated, start-at-zero counters.
        adds = int(c.get("addCnt", 0) or 0)
        rems = int(c.get("remCnt", 0) or 0)
        d_add = adds - cl.adds_prev if adds >= cl.adds_prev else 0
        d_rem = rems - cl.rems_prev if rems >= cl.rems_prev else 0
        if cl.fills_prev is None or tx_restart:
            d_add = d_rem = 0
        cl.adds_prev = adds
        cl.rems_prev = rems
        cl.fills_prev = fills
        cl.init_gen = gen
        if tx_restart or rx_reinit:
            cl.armed = False
        if not cl.armed:
            # Locked, not Locked+: some receivers never reach Locked+, and Locked
            # already means the clock offset is usable and the RX is steering.
            if int(c.get("status", -2)) < 1:
                return
            cl.armed = True
            delta = d_add = d_rem = 0  # events before arming are start-up
            if cl.first_seen == 0.0:
                cl.first_seen = now

        start = now - (now % BUCKET_S)
        if not cl.buckets or cl.buckets[-1].start != start:
            cl.buckets.append(_Bucket(start=start))
        b = cl.buckets[-1]
        b.fills += delta
        b.adds += d_add
        b.rems += d_rem
        b.net_max_us = max(b.net_max_us, int(c.get("nqRecLatency", 0) or 0))
        b.loop_max_us = max(b.loop_max_us, int(c.get("rxLoopMaxUs", 0) or 0))
        b.reserve_us = max(b.reserve_us, int(c.get("silenceThrMs", 0) or 0) * 1000)
        while cl.buckets and cl.buckets[0].start < now - DAY_S:
            cl.buckets.popleft()

    def _window(self, cl: _Client, now: float, span_s: int) -> dict:
        sel = [b for b in cl.buckets if b.start >= now - span_s]
        net = max((b.net_max_us for b in sel), default=0)
        loop = max((b.loop_max_us for b in sel), default=0)
        reserve = max((b.reserve_us for b in sel), default=0)
        return {
            "fills": sum(b.fills for b in sel),
            "adds": sum(b.adds for b in sel),
            "rems": sum(b.rems for b in sel),
            "netMaxUs": net,
            "loopMaxUs": loop,
            "reserveUs": reserve,
            "floorUs": floor_us(loop, reserve, net),
            "coveredS": int(min(span_s, now - cl.first_seen)) if cl.first_seen else 0,
        }

    def summary(self, now: float | None = None) -> dict:
        """Per-receiver windows and the fleet limit.

        Returns:
            {"clients": {name: {"h1": {...}, "h24": {...}}},
             "fleet": {"floorUs", "limitedBy", "term", "gaps1h", "gaps24h",
                       "coveredS"}}
        """
        now = time.time() if now is None else now
        out: dict = {}
        fleet = {"floorUs": 0, "limitedBy": "", "term": "", "gaps1h": 0,
                 "gaps24h": 0, "coveredS": 0}
        for name, cl in self._clients.items():
            h1 = self._window(cl, now, HOUR_S)
            h24 = self._window(cl, now, DAY_S)
            out[name] = {"h1": h1, "h24": h24, "armed": cl.armed}
            fleet["gaps1h"] += h1["fills"]
            fleet["gaps24h"] += h24["fills"]
            if (now - cl.last_seen > STALE_S) or not cl.first_seen:
                continue
            fleet["coveredS"] = max(fleet["coveredS"], h24["coveredS"])
            if h24["floorUs"] > fleet["floorUs"]:
                device_us = max(2 * h24["loopMaxUs"], h24["reserveUs"])
                fleet["floorUs"] = h24["floorUs"]
                fleet["limitedBy"] = name
                fleet["term"] = "network" if h24["netMaxUs"] >= device_us else "device"
        return {"clients": out, "fleet": fleet}
