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

"""Tests for validate_tx_config_yaml and the load-time integer guard.

A txConfig that is valid YAML can still take TX down: "offset_us: -34000# 273" (no
space before '#') parses as the string "-34000# 273", and TX crash-looped on the
TypeError at every restart. The WebUI now rejects it at save time, and a hand-edited
file that slips through falls back to the default with an error instead.
"""

import os

from nimRum.tx.nimRumTxCfg import nimRumTxCfg, validate_tx_config_yaml

_PKG_CFG = os.path.join(os.path.dirname(__file__), "..", "nimRum", "txConfig.yaml")

_GOOD = """nimRumTXConfig:
  latency_us: 100000
  clients:
  - name: speaker1
    offset_us: 273   # calibrated
    volCal: 30
  - name: speaker2
    volCal: -4
"""


def test_the_shipped_config_is_valid() -> None:
    with open(_PKG_CFG) as f:
        ok, err = validate_tx_config_yaml(f.read())
    assert ok, err


def test_a_good_config_passes() -> None:
    assert validate_tx_config_yaml(_GOOD) == (True, "")


def test_comment_without_space_is_rejected_with_a_hint() -> None:
    bad = _GOOD.replace("offset_us: 273   # calibrated", "offset_us: -34000# 273")
    ok, err = validate_tx_config_yaml(bad)
    assert not ok
    assert "speaker1" in err and "offset_us" in err
    assert "space before it" in err


def test_unit_suffix_is_rejected() -> None:
    ok, err = validate_tx_config_yaml(_GOOD.replace("latency_us: 100000", "latency_us: 100ms"))
    assert not ok and "latency_us" in err


def test_duplicate_client_is_rejected() -> None:
    ok, err = validate_tx_config_yaml(_GOOD.replace("name: speaker2", "name: speaker1"))
    assert not ok and "twice" in err


def test_client_without_name_is_rejected() -> None:
    ok, err = validate_tx_config_yaml(_GOOD.replace("  - name: speaker2\n", "  - volCal2: 1\n"))
    assert not ok and "no 'name'" in err


def test_load_falls_back_instead_of_crashing(capsys) -> None:
    cfg = object.__new__(nimRumTxCfg)
    cfg.clientData = [{"name": "speaker1", "offset_us": 273},
                      {"name": "speaker3", "offset_us": "-34000# 273"},
                      {"name": "speaker2"}]
    assert cfg._getCliInts("offset_us", default=0) == [273, 0, 0]
    assert "speaker3" in capsys.readouterr().err
