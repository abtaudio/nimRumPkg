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

"""A latency set at runtime is written to txConfig.yaml, comments intact."""

import os
import shutil
import sys

import pytest
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nimRum.tx.nimRumTxCfg import (  # noqa: E402
    nimRumTxCfg,
    set_top_level_scalar,
)

EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "nimRum", "txConfig.yaml")


def _cfg_for(path: str) -> nimRumTxCfg:
    """A config object pointing at path, without running the hardware init."""
    cfg = nimRumTxCfg.__new__(nimRumTxCfg)
    cfg.configFile = path
    cfg.latency = 100000
    return cfg


def _latency_in(path) -> int:
    with open(path) as f:
        return yaml.safe_load(f)["nimRumTXConfig"]["latency_us"]


def test_value_and_trailing_comment_updated_in_place():
    # Arrange
    text = "nimRumTXConfig:\n  latency_us: 100000 # [us] budget\n  logEnable: 0\n"

    # Act
    out = set_top_level_scalar(text, "latency_us", "80000")

    # Assert
    assert out == "nimRumTXConfig:\n  latency_us: 80000 # [us] budget\n  logEnable: 0\n"


def test_missing_key_is_added_at_block_indent():
    # Arrange
    text = "nimRumTXConfig:\n    logEnable: 0\n"

    # Act
    out = set_top_level_scalar(text, "latency_us", "80000")

    # Assert
    assert yaml.safe_load(out)["nimRumTXConfig"] == {"latency_us": 80000, "logEnable": 0}
    assert out.splitlines()[1] == "    latency_us: 80000"


def test_nested_key_of_same_name_is_not_touched():
    # Arrange: a deeper latency_us must not be mistaken for the top-level one
    text = ("nimRumTXConfig:\n  clients:\n    - name: a\n      latency_us: 5\n"
            "  latency_us: 100000\n")

    # Act
    out = set_top_level_scalar(text, "latency_us", "70000")

    # Assert
    parsed = yaml.safe_load(out)["nimRumTXConfig"]
    assert parsed["latency_us"] == 70000
    assert parsed["clients"][0]["latency_us"] == 5


def test_no_root_block_raises():
    with pytest.raises(ValueError):
        set_top_level_scalar("other: 1\n", "latency_us", "1")


def test_shipped_example_keeps_every_other_line(tmp_path):
    # Arrange
    target = tmp_path / "txConfig.yaml"
    shutil.copy(EXAMPLE, target)
    before = target.read_text().splitlines()
    cfg = _cfg_for(str(target))

    # Act
    cfg.set_latency(85000)

    # Assert: only the latency line changed, and the file still parses
    after = target.read_text().splitlines()
    changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
    assert len(before) == len(after)
    assert len(changed) == 1 and "latency_us: 85000" in after[changed[0]]
    assert _latency_in(target) == 85000
    assert cfg.latency == 85000


def test_symlinked_config_updates_the_target(tmp_path):
    # Arrange
    real = tmp_path / "LX61.yaml"
    real.write_text("nimRumTXConfig:\n  latency_us: 100000\n")
    link = tmp_path / "txConfig.yaml"
    link.symlink_to(real)

    # Act
    _cfg_for(str(link)).set_latency(90000)

    # Assert
    assert link.is_symlink()
    assert _latency_in(real) == 90000


@pytest.mark.parametrize("bad", [None, "80000", 80000.0, True, 0, -5, 10_000_001])
def test_invalid_values_rejected_and_nothing_changes(tmp_path, bad):
    # Arrange
    target = tmp_path / "txConfig.yaml"
    target.write_text("nimRumTXConfig:\n  latency_us: 100000\n")
    cfg = _cfg_for(str(target))

    # Act / Assert
    with pytest.raises(ValueError):
        cfg.set_latency(bad)
    assert _latency_in(target) == 100000
    assert cfg.latency == 100000


def test_unwritable_config_keeps_memory_value(tmp_path):
    # Arrange
    cfg = _cfg_for(str(tmp_path / "missing" / "txConfig.yaml"))

    # Act / Assert
    with pytest.raises(OSError):
        cfg.set_latency(80000)
    assert cfg.latency == 100000
