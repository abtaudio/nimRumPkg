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

"""Per-client state must follow the client NAME, not its position.

Runtime client ids are positions among the ENABLED clients, so they shift when a
client is enabled or disabled. Anything persisted by id then lands on another
device: a scene mute stored for id 7 would silence whichever client became id 7.
"""

import sys
import types

import flask
import pytest

for _name in ("lirc", "RPi", "RPi.GPIO", "gpiozero"):
    sys.modules.setdefault(_name, types.ModuleType(_name))

from nimRum.tx.nimRumTxCfg import (  # noqa: E402
    scene_state_from_file,
    scene_state_to_file,
)

FULL = ["spk1", "spk2", "spk3", "spk4", "spk5", "spk6", "spk7", "spk8", "spk9", "spk10"]


def test_legacy_index_file_is_read_against_the_current_list():
    # Arrange: a v1 (index-keyed) file, clients 7-9 muted under the full list
    data = {"groups": [[0, 1], [7, 8, 9]], "sceneMute": {"7": True, "8": True, "9": True}}

    # Act
    mute, groups, saved_mute, saved_groups, legacy = scene_state_from_file(data, FULL)

    # Assert
    assert legacy
    assert [FULL[i] for i, m in mute.items() if m] == ["spk8", "spk9", "spk10"]
    assert saved_groups == [["spk1", "spk2"], ["spk8", "spk9", "spk10"]]
    assert sorted(i for g in groups for i in g) == list(range(len(FULL)))


def test_mute_follows_the_name_when_the_enabled_set_changes():
    # Arrange: spk8, spk9 muted; then spk2 and spk3 are disabled, so every later id shifts
    data = scene_state_to_file({7: True, 8: True}, [[i] for i in range(len(FULL))],
                               FULL, {}, [])
    reduced = [n for n in FULL if n not in ("spk2", "spk3")]

    # Act
    mute, _, _, _, legacy = scene_state_from_file(data, reduced)

    # Assert: still spk8 and spk9, now at ids 5 and 6; the device now at id 7 is not muted
    assert not legacy
    assert [reduced[i] for i, m in mute.items() if m] == ["spk8", "spk9"]
    assert mute[reduced.index("spk10")] is False


def test_disabled_clients_keep_their_mute_and_group_across_a_save():
    # Arrange: spk8 muted and grouped with spk9, then spk8 is disabled
    data = {"version": 2, "sceneMute": {"spk8": True}, "groups": [["spk8", "spk9"]]}
    reduced = [n for n in FULL if n != "spk8"]
    mute, groups, saved_mute, saved_groups, _ = scene_state_from_file(data, reduced)

    # Act: a save while spk8 is away, then spk8 comes back
    out = scene_state_to_file(mute, groups, reduced, saved_mute, saved_groups)
    mute2, groups2, _, _, _ = scene_state_from_file(out, FULL)

    # Assert
    assert mute2[FULL.index("spk8")] is True
    assert [FULL.index("spk8"), FULL.index("spk9")] in [sorted(g) for g in groups2]


def test_unknown_names_and_out_of_range_indices_are_dropped():
    data_v1 = {"sceneMute": {"42": True}, "groups": [[42]]}
    mute, groups, _, _, _ = scene_state_from_file(data_v1, FULL)
    assert not any(mute.values())
    assert len(groups) == len(FULL)


CONFIG = """nimRumTXConfig:
  startupVolume: 90
  clients:
  - name: spk1
    volCal: 1 # cal: a
    layouts:
      stereo:
        channel: 0
        level: 6
  - name: spk2
    enabled: false
    volCal: 2
    layouts:
      stereo:
        channel: 1
        level: 6
  - name: spk7
    volCal: 3
    layouts:
      stereo:
        channel: 1
        level: 6

  virtualChannels:
  - channelNumber: 13
"""


@pytest.fixture()
def levels_client(tmp_path, monkeypatch):
    # routes_levels imports from the WebUI app module, which starts a status-polling
    # thread on import. Stand in for it with the four names the blueprint needs.
    import threading

    cfg = tmp_path / "txConfig.yaml"
    cfg.write_text(CONFIG)
    stub = types.ModuleType("nimRum.tx_webui.app")
    stub.STATIC_DIR = str(tmp_path)
    stub._find_tx_config_path = lambda: str(cfg)
    stub._status_cache = {"txOnline": False}
    stub._status_lock = threading.Lock()
    monkeypatch.setitem(sys.modules, "nimRum.tx_webui.app", stub)
    monkeypatch.delitem(sys.modules, "nimRum.tx_webui.routes_levels", raising=False)
    from nimRum.tx_webui import routes_levels

    app = flask.Flask(__name__)
    app.register_blueprint(routes_levels.levels_bp)
    return app.test_client(), cfg


def test_levels_save_matches_clients_by_name(levels_client):
    client, cfg = levels_client

    # Act: the page sends spk7 first and leaves spk2 out
    resp = client.post("/api/levels/save", json={"clients": [
        {"name": "spk7", "volStereoAdj": 11, "volMultiAdj": 0, "volCal": 30},
        {"name": "spk1", "volStereoAdj": 7, "volMultiAdj": 0, "volCal": 5},
    ]})

    # Assert
    assert resp.get_json() == {"ok": True}
    text = cfg.read_text()
    blocks = text.split("  - name: ")
    assert "volCal: 5 # cal: a" in blocks[1] and "level: 7" in blocks[1]
    assert "volCal: 2" in blocks[2] and "level: 6" in blocks[2]  # untouched
    assert "volCal: 30" in blocks[3] and "level: 11" in blocks[3]
