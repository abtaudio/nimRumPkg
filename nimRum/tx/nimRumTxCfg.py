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

import json
import os
import shutil
import sys

import yaml

try:
    from yaml import CLoader as Loader
except ImportError:
    from yaml import Loader

from nimRum.common import nimRumRotaryEnc
from nimRum.tx import nimRumTxLanCtrl, nimRumTxRemote

# Scene state file (groups + scene_mute), stored next to config. Version 2 keys every
# client by NAME. Version 1 keyed by client index, which is the position among the
# ENABLED clients, so enabling or disabling a client moved its mute and group onto
# another device.
_SCENE_STATE_FILENAME = "nimRumSceneState.json"
_SCENE_STATE_VERSION = 2


def scene_state_from_file(data: dict, names: list) -> tuple:
    """Turn a scene-state file into runtime state for the enabled clients.

    Args:
        data: The parsed JSON file, version 1 (index keys) or 2 (name keys).
        names: Names of the enabled clients; the position is the runtime client id.

    Returns:
        (mute, groups, saved_mute, saved_groups, legacy): mute is {client id: bool},
        groups a list of lists of client ids covering every enabled client,
        saved_mute {name: bool} and saved_groups (lists of names) as stored,
        including clients that are disabled now, and legacy is True for a
        version 1 file, whose indices are read against the current list.
    """
    legacy = data.get("version", 1) < _SCENE_STATE_VERSION
    if legacy:
        def _name(key):
            idx = int(key)
            return names[idx] if 0 <= idx < len(names) else None
        saved_mute = {}
        for key, val in data.get("sceneMute", {}).items():
            name = _name(key)
            if name is not None:
                saved_mute[name] = bool(val)
        saved_groups = []
        for grp in data.get("groups", []):
            members = [_name(k) for k in grp]
            members = [m for m in members if m is not None]
            if members:
                saved_groups.append(members)
    else:
        saved_mute = {str(k): bool(v) for k, v in data.get("sceneMute", {}).items()}
        saved_groups = [[str(m) for m in grp] for grp in data.get("groups", []) if grp]

    ids = {name: i for i, name in enumerate(names)}
    mute = {i: saved_mute.get(name, False) for i, name in enumerate(names)}
    groups = []
    covered = set()
    for grp in saved_groups:
        members = [ids[m] for m in grp if m in ids and ids[m] not in covered]
        if members:
            groups.append(members)
            covered.update(members)
    groups.extend([i] for i in range(len(names)) if i not in covered)
    return mute, groups, saved_mute, saved_groups, legacy


def scene_state_to_file(mute: dict, groups: list, names: list, saved_mute: dict,
                        saved_groups: list) -> dict:
    """Build a version-2 scene-state file from runtime state.

    Clients that are disabled now keep what was stored for them: their mute, and
    their membership in the group they shared with clients that are still enabled
    (or their own group if none of those are).
    """
    out_mute = dict(saved_mute)
    for cli_id, val in mute.items():
        if 0 <= cli_id < len(names):
            out_mute[names[cli_id]] = bool(val)
    out_groups = [[names[i] for i in grp if 0 <= i < len(names)] for grp in groups]
    out_groups = [g for g in out_groups if g]
    enabled = set(names)
    for grp in saved_groups:
        away = [m for m in grp if m not in enabled]
        if not away:
            continue
        home = next((g for g in out_groups if any(m in g for m in grp)), None)
        if home is None:
            out_groups.append(away)
        else:
            home.extend(m for m in away if m not in home)
    return {"version": _SCENE_STATE_VERSION, "sceneMute": out_mute, "groups": out_groups}

# Volume range — must match the library's maximum volume (7-bit wire protocol)
VOL_MAX = 127

# The top-level key every txConfig.yaml setting lives under.
TX_CONFIG_ROOT_KEY = "nimRumTXConfig"

# Per-client fields that TX does arithmetic on or passes to the C library. YAML
# parses "offset_us: -34000# 273" (a comment without a space before '#') as the
# STRING "-34000# 273", and a str in one of these crash-looped TX on every
# restart. Validated at save time (validate_tx_config_yaml) and again at load.
_TX_CLI_INT_FIELDS = ("offset_us", "volCal")
_TX_INT_FIELDS = ("latency_us", "startupVolume")


def _is_intlike(val) -> bool:
    """True if val is an int, or a float/str that converts cleanly to an int."""
    if isinstance(val, bool):
        return False
    if isinstance(val, int):
        return True
    if isinstance(val, float):
        return val.is_integer()
    try:
        int(str(val).strip())
        return True
    except (TypeError, ValueError):
        return False


def _int_hint(val) -> str:
    """A short hint for the most likely cause of a non-integer value."""
    if isinstance(val, str) and "#" in val:
        return " A '#' comment needs a space before it (write '-34000 # note')."
    return " Remove any unit suffix (write 710, not 710us)."


def validate_tx_config_yaml(content: str):
    """Validate txConfig.yaml text before it is written.

    Returns (ok, error_message); error_message is "" when ok is True. Catches
    valid YAML that would take TX down: a non-integer in a numeric field, a
    client without a name, or the same client listed twice.
    """
    try:
        parsed = yaml.safe_load(content)
    except yaml.YAMLError as e:
        return False, f"YAML syntax error: {e}"
    if not isinstance(parsed, dict):
        return False, f"YAML must be a mapping (dict), got {type(parsed).__name__}"
    section = parsed.get(TX_CONFIG_ROOT_KEY)
    if not isinstance(section, dict):
        return False, f"Missing or malformed '{TX_CONFIG_ROOT_KEY}' section"
    for field in _TX_INT_FIELDS:
        if field in section and not _is_intlike(section[field]):
            return False, (f"'{field}' must be an integer, got {section[field]!r}."
                           + _int_hint(section[field]))
    clients = section.get("clients", [])
    if not isinstance(clients, list):
        return False, "'clients' must be a list"
    seen = set()
    for i, cli in enumerate(clients):
        if not isinstance(cli, dict) or not cli.get("name"):
            return False, f"Client number {i + 1} has no 'name'"
        name = cli["name"]
        if name in seen:
            return False, f"Client '{name}' is listed twice"
        seen.add(name)
        for field in _TX_CLI_INT_FIELDS:
            if field in cli and not _is_intlike(cli[field]):
                return False, (f"Client '{name}': '{field}' must be an integer, got "
                               f"{cli[field]!r}." + _int_hint(cli[field]))
    return True, ""

# Accepted range for a latency set at runtime, in us. The lower bound only rejects
# nonsense; whether a value is too low for the fleet is TX's per-client validation
# against measured network minimums. The upper bound is a typo guard (10 s).
LATENCY_US_MIN = 1
LATENCY_US_MAX = 10_000_000


def set_top_level_scalar(text: str, key: str, value: str) -> str:
    """Set one scalar directly under ``nimRumTXConfig:`` in YAML text.

    Edits the one line in place so the user's comments, ordering and layout
    survive, which a load/dump round trip would destroy. A trailing comment on
    the line is kept. If the key is absent it is added as the first entry of
    the block, at the block's own indentation.

    Args:
        text: The whole txConfig.yaml content.
        key: A key at the first level under nimRumTXConfig.
        value: The new value, already formatted as YAML.

    Returns:
        The updated text.

    Raises:
        ValueError: If there is no ``nimRumTXConfig:`` block.
    """
    lines = text.splitlines(keepends=True)
    root = next((i for i, ln in enumerate(lines)
                 if ln.rstrip() == TX_CONFIG_ROOT_KEY + ":"), None)
    if root is None:
        raise ValueError("no " + TX_CONFIG_ROOT_KEY + ": block")

    indent = None
    for i in range(root + 1, len(lines)):
        ln = lines[i]
        stripped = ln.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lead = len(ln) - len(ln.lstrip(" "))
        if lead == 0:
            break  # next top-level key: the block has ended
        if indent is None:
            indent = lead
        if lead != indent or not stripped.startswith(key + ":"):
            continue
        rest = stripped[len(key) + 1:]
        hash_at = rest.find(" #")
        comment = rest[hash_at:] if hash_at >= 0 else ""
        eol = "\n" if ln.endswith("\n") else ""
        lines[i] = " " * indent + key + ": " + value + comment + eol
        return "".join(lines)

    lines.insert(root + 1, " " * (indent or 2) + key + ": " + value + "\n")
    return "".join(lines)

# One wire volume step in dB. The PCM512x/TAS5756M hardware mixer is 0.5 dB per
# register step, and the software volume curve is matched to it, so this holds
# for every supported DAC. Anything that converts a measured dB into a
# volume value must go through this.
VOL_DB_PER_STEP = 0.5

# The two Levels-tab sliders each map onto one layout entry, with the fallback
# used when a client has no entry for that specific layout. Kept in one place
# because the read path (snapshots), the write path (setLevelForLayout) and
# routes_levels.py must agree, or a slider silently edits nothing.
STEREO_LAYOUT_KEYS = ("stereo", "default")
MULTI_LAYOUT_KEYS = ("5.1(side)", "default")



def _createConfigTemplate(configFile: str, example: str) -> None:
    """Write the shipped example as a first-run txConfig.yaml.

    The same idea as the RX's rxConfig.last: a first start gives the user a file to
    edit instead of an error. TX then runs on the template, so the WebUI is up and
    its Config tab can be used to fill in the real receiver hostnames.

    Args:
        configFile: where TX looks for its configuration.
        example: the example shipped inside the package.
    """
    try:
        os.makedirs(os.path.dirname(os.path.abspath(configFile)), exist_ok=True)
        with open(example) as src, open(configFile, "x") as dst:
            dst.write(src.read())
    except OSError as e:
        print("Could not create a template at " + configFile + ": {}".format(e))
        return
    print("No TX configuration found - created a template: " + configFile)
    print(" Edit 'clients' to list your receivers' hostnames, then restart TX. The")
    print(" Web UI's Config tab (runNimRumWebUI) edits this file and the receivers' and")
    print(" sources' config files too, and checks them before saving.")

class nimRumTxCfg(nimRumTxRemote.nimRumTxRemote, nimRumTxLanCtrl.nimRumTxLanCtrl):
    def __init__(
        self,
        volumeCallback,
        latencyCallback,
        configFile="./txConfig.yaml",
    ):

        self.volumeCallback = volumeCallback
        self.latencyCallback = latencyCallback
        self.configFile = configFile

        nimRumTxLanCtrl.nimRumTxLanCtrl.__init__(self)

        # The example ships at the package root (nimRum/txConfig.yaml), one level
        # above this module.
        pkgDir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        example = os.path.join(pkgDir, "txConfig.yaml")
        if not os.path.exists(configFile):
            _createConfigTemplate(configFile, example)
        try:
            print("Reading: " + configFile)
            with open(configFile) as cfgFile:
                self.cfg = yaml.load(cfgFile, Loader=Loader)["nimRumTXConfig"]
        except Exception as e:
            print("Failed opening TX configuration file: " + configFile)
            print("Error message:{}".format(e))
            print(" You can find an example here: " + example)
            quit()

        # startupVolume is deliberately low-but-audible: after a restart or a
        # power cut TX comes up quiet rather than at whatever the last session
        # was using. The live volume is runtime state and is never written back.
        self.volume = self._getTxVal("startupVolume", default=10)

        # printLevel — printout verbosity, same names and values as rxConfig.yaml.
        # NOTE by default. Per-reply-queue and per-cycle status detail sits at
        # debug, because at note it would flood the journal and rotate out older
        # evidence; note carries only the low-rate 'alive' heartbeat and
        # lifecycle lines.
        # Set printLevel: warn to quieten.
        self.printLevel = self._getTxVal("printLevel", default="note")
        self.latency = self._getTxVal("latency_us", default=100000)
        self.logEnable = self._getTxVal("logEnable", default=0)
        defTmp = os.path.dirname(os.path.abspath(configFile))
        self.logPath = self._getTxVal("logPath", default=defTmp)
        self.pcmDevInputName = self._getTxVal("pcmDevInputName", default="")
        self.clientData = self._getTxVal("clients", default=[])
        self.virtualChannels = self._getTxVal("virtualChannels", default=[])
        self.cliIdErrorInsertion = self._getTxVal("cliIdErrorInsertion", default=-1)

        # SSH key for fleet communication (relative to txConfig.yaml directory)
        ssh_key_name = self._getTxVal("ssh_key", default="id_nimrum")
        cfg_dir = os.path.dirname(os.path.abspath(configFile))
        self.ssh_key_path = os.path.join(cfg_dir, ssh_key_name)

        self.numOfCli = len(self.clientData)

        # Filter: only enabled clients are passed to the C layer
        allEnabled = self._getCliVals("enabled", default=True)
        self._enabledMask = [bool(e) for e in allEnabled]
        self._disabledNames = [
            self.clientData[i].get("name", "?")
            for i in range(self.numOfCli) if not self._enabledMask[i]
        ]
        if self._disabledNames:
            print("Disabled clients (not sent to C): {}".format(self._disabledNames))

        # Rebuild clientData with only enabled clients
        self.clientData = [self.clientData[i] for i in range(self.numOfCli) if self._enabledMask[i]]
        self.numOfCli = len(self.clientData)
        self.cliIds = list(range(0, self.numOfCli))

        self.cliNames = self._getCliVals("name", default="Missing")
        self.cliLocation = self._getCliVals("location")
        self.cliVolCal = self._getCliInts("volCal", default=0)
        self.cliLatencyOffset = self._getCliInts("offset_us", default=0)

        # Channel layout system
        self.channelLayouts = self._getTxVal("channelLayouts", default={})
        self.defaultLayout = self._getTxVal("default_layout", default="stereo")
        self.activeLayout = self.defaultLayout

        # Parse per-client layout mappings
        self._clientLayouts = []  # list of dicts: {layoutName: {channel, level}}
        for cli in self.clientData:
            layouts = cli.get("layouts", None)
            if layouts is None:
                print("ERROR: Client '{}' missing 'layouts' key in txConfig".format(
                    cli.get("name", "?")))
                quit()
            self._clientLayouts.append(layouts)

        # Snapshots of layouts.*.level, for the Levels tab and printCfg only.
        # getVolume reads the layouts dict directly — see getVolume for why
        # these must never be added on top of it.
        self.cliVolStereoAdj = [0] * self.numOfCli
        self.cliVolMultiAdj = [0] * self.numOfCli
        for cliId in self.cliIds:
            self._refreshVolAdjSnapshots(cliId)

        self.latencyError = 0
        self.activeChannels = 0

        # Two-layer mute state
        self.temporary_mute = False
        self.scene_mute = {cli_id: False for cli_id in self.cliIds}
        self.groups = [[cli_id] for cli_id in self.cliIds]

        # Load persisted scene state (groups + scene_mute)
        self._scene_state_file = os.path.join(
            os.path.dirname(os.path.abspath(configFile)),
            _SCENE_STATE_FILENAME,
        )
        self._load_scene_state()


        # #### Set CODEC for audio transport ####
        CODEC_NONE = 0 # 'Empty', dummy packets are sent
        CODEC_WAVE = 1 # RAW samples, probably just ONE channel per client reasonable
        CODEC_FLAC = 2 # Lossless, 2 channels/client. Mind TX CPU load with many channels
        CODEC_OPUS = 3 # Loss concealment, 2 channels/client. Mind TX CPU load
        CODEC_MAP = {"WAVE": CODEC_WAVE, "FLAC": CODEC_FLAC, "OPUS": CODEC_OPUS, "NONE": CODEC_NONE}
        codec_val = self._getTxVal("codec", default=CODEC_WAVE)
        if isinstance(codec_val, str):
            codec_val = CODEC_MAP.get(codec_val.upper(), CODEC_WAVE)
        self.codec = codec_val

        testErrFound = False
        # WAVE codec: only 1 channel per client
        if self.codec == CODEC_WAVE:
            for idx, layouts in enumerate(self._clientLayouts):
                for entry in layouts.values():
                    if entry is None:
                        continue
                    # New format uses integer channel, not list
                    ch = entry.get("channel")
                    if isinstance(ch, list) and len(ch) > 1:
                        print("Found > 1 channels assigned to client {}, in CODEC_WAVE mode"
                              .format(idx))
                        testErrFound = True
        if testErrFound:
            print("See {} for more info".format(__file__))
            quit()

        # Validate channel numbers are within input array bounds (0-31)
        MAX_CHANNEL_NUMBER = 31
        for idx, layouts in enumerate(self._clientLayouts):
            for entry in layouts.values():
                if entry is None:
                    continue
                ch = entry.get("channel")
                if ch is not None and ch > MAX_CHANNEL_NUMBER:
                    print("ERROR: Client {} uses channel {}, max is {}".format(
                              idx, ch, MAX_CHANNEL_NUMBER))
                    quit()

        for virtCh in self.virtualChannels:
            chNum = virtCh.get("channelNumber", 0)
            if chNum > MAX_CHANNEL_NUMBER:
                print("ERROR: virtualChannel {} exceeds max channel number {}".format(
                          chNum, MAX_CHANNEL_NUMBER))
                quit()

        nimRumTxRemote.nimRumTxRemote.__init__(self,
            remote=self._getTxVal("remoteModel", default="LG_AKB72915207"),
            up=self._getTxVal("keyUp", default="KEY_VOLUMEUP"),
            down=self._getTxVal("keyDown", default="KEY_VOLUMEDOWN"),
            mute=self._getTxVal("keyMute", default="KEY_MUTE"),
            timeError=self._getTxVal("keyTimeError", default="KEY_RED")
            )

        # Without a remote, the rotary encoder injects a latency offset (for
        # testing timing error)
        if not self.lircAvailable:
            self.nimRumRotaryEnc = nimRumRotaryEnc.nimRumRotaryEnc(callback=self.latencyErrorRotate)

        self.printCfg()
        sys.stdout.flush()

    def getPrintLevel(self) -> int:
        """Resolve printLevel to the value the C library expects.

        Accepts err/warn/note/debug or 0-3, matching nimRumRxCfg.getPrintLevel.

        Returns:
            0=ERR, 1=WARN, 2=NOTE, 3=DEBUG.
        """
        levels = {"err": 0, "warn": 1, "note": 2, "debug": 3}
        val = self.printLevel

        if isinstance(val, str):
            level = levels.get(val.strip().lower())
            if level is None:
                print(
                    f"WARNING: printLevel '{val}' is unknown. "
                    f"Use one of {sorted(levels)}. Falling back to 'warn'."
                )
                return levels["warn"]
            return level

        if isinstance(val, int) and not isinstance(val, bool) and 0 <= val <= 3:
            return val

        print(f"WARNING: printLevel {val!r} is invalid. Falling back to 'warn'.")
        return levels["warn"]

    def _getTxVal(self, keyName, default=None):
        res = default
        if keyName in self.cfg:
            res = self.cfg[keyName]
        else:
            print("Using default value for: " + str(keyName) + " = " + str(default))

        return res

    def _getCliVals(self, keyName, default=None):
        res = []
        for idx, d in enumerate(self.clientData):
            if keyName in d:
                res.append(d[keyName])
            else:
                print("Using default value for client number {}/{}: {}={}".format(
                    idx, d["name"], keyName, default))

                res.append(default)
        return res

    def _getCliInts(self, keyName, default=0):
        """Like _getCliVals, but a non-integer falls back to default with a loud error.

        A hand-edited file can still bypass the save-time check, and one bad value
        must not keep TX from starting - it used to crash-loop it with a TypeError.
        """
        res = []
        for val, d in zip(self._getCliVals(keyName, default=default), self.clientData):
            if _is_intlike(val):
                res.append(int(float(val)) if isinstance(val, float) else int(str(val).strip()))
            else:
                print("txConfig ERROR: client {}: {} = {!r} is not an integer, using {}.{}"
                      .format(d.get("name"), keyName, val, default, _int_hint(val)),
                      file=sys.stderr)
                res.append(default)
        return res

    def _printList(self, name, L):
        print("".join("{0:<17}".format(str(k)) for k in [name] + L))

    def printCfg(self):
        print("#### txConfig:")
        self._printList("Index:", self.cliIds)
        self._printList("Name:", self.cliNames)
        self._printList("Location:", self.cliLocation)
        self._printList("Vol.Adj. stereo:", self.cliVolStereoAdj)
        self._printList("Vol.Adj. multi:", self.cliVolMultiAdj)
        print("  Default layout: " + self.defaultLayout)
        print("####")

    def volumeUp(self):
        if self.temporary_mute:
            self.temporary_mute = False
        else:
            self.volume = min(self.volume + 2, VOL_MAX)
        self.volumeCallback()

    def volumeDown(self):
        if self.temporary_mute:
            self.temporary_mute = False
        else:
            self.volume = max(self.volume - 2, 0)
        self.volumeCallback()

    def volumeMuteToggle(self):
        self.temporary_mute = not self.temporary_mute
        self.volumeCallback()

    def latencyErrorToggle(self):
        if self.cliIdErrorInsertion == -1:
            print("cliIdErrorInsertion not set")
            return

        if self.latencyError == 0:
            self.latencyError = 100
        elif self.latencyError == 100:
            self.latencyError = 500
        elif self.latencyError == 500:
            self.latencyError = 1000
        elif self.latencyError == 1000:
            self.latencyError = 2000
        elif self.latencyError == 2000:
            self.latencyError = 10000
        elif self.latencyError >= 10000:
            self.latencyError = 0

        print(
            "#### "
            + self.cliNames[self.cliIdErrorInsertion]
            + ", error insertion: "
            + str(self.latencyError)
        )
        self.latencyCallback(cliId=self.cliIdErrorInsertion, error=self.latencyError)

    def latencyErrorRotate(self, val, dir):
        if self.cliIdErrorInsertion == -1:
            print("cliIdErrorInsertion not set")
            return

        self.latencyError = val * 20

        print(
            "#### "
            + self.cliNames[self.cliIdErrorInsertion]
            + ", error insertion: "
            + str(self.latencyError)
        )
        self.latencyCallback(cliId=self.cliIdErrorInsertion, error=self.latencyError)

    def getVolume(self, cliId):
        """Get configured volume for a client (ignoring mute layers).

        Three terms, all in wire volume steps: the main volume, the active
        layout's level, and volCal.

        The layout level is read via getLevelForLayout only. cliVolStereoAdj /
        cliVolMultiAdj are snapshots of the *same* layouts.*.level fields, kept
        for the Levels tab, so adding them here would count the layout level
        twice and skew every level calibration.
        """
        level = self.getLevelForLayout(cliId, self.activeLayout)
        volCal = self.cliVolCal[cliId]
        volRes = int(round(self.volume + level + volCal))

        if volRes <= 0:
            return 0
        elif volRes > VOL_MAX:
            return VOL_MAX
        else:
            return volRes

    def getMeasurementVolume(self):
        """Wire volume to use while acoustically measuring a single speaker.

        Deliberately excludes every per-speaker term — layout level and volCal
        — so the measurement reports the speaker's *physical* level rather than
        the level it happens to be trimmed to. Without this, a re-run measures
        the correction applied by the previous run and cancels it.

        Main volume is kept, unchanged, for two reasons: it is common to every
        speaker and therefore drops out of the between-speaker comparison, and
        it is the one knob the user controls. Deliberately no floor is applied —
        raising the level on the user's behalf could send an unexpectedly loud
        chirp into a speaker. Too quiet is caught and reported by the
        signal-level check instead.
        """
        return max(0, min(VOL_MAX, int(self.volume)))

    def getChannelForLayout(self, cliId, layoutName):
        """Get channel number for a client in a given layout.

        Returns None if client is silent (not mapped) in this layout.
        """
        layouts = self._clientLayouts[cliId]
        entry = layouts.get(layoutName)
        if entry is None:
            entry = layouts.get("default")
        if entry is None:
            return None
        return entry.get("channel")

    def getLevelForLayout(self, cliId, layoutName):
        """Get level (dB adj, in wire volume steps) for a client in a layout."""
        layouts = self._clientLayouts[cliId]
        entry = layouts.get(layoutName)
        if entry is None:
            entry = layouts.get("default")
        if entry is None:
            return 0
        return entry.get("level", 0)

    def _layoutEntry(self, cliId, layoutKeys):
        """First existing layout entry for a client, in fallback order."""
        layouts = self._clientLayouts[cliId]
        for key in layoutKeys:
            entry = layouts.get(key)
            if entry is not None:
                return entry
        return None

    def _refreshVolAdjSnapshots(self, cliId):
        """Re-read the Levels-tab snapshots from the layouts dict."""
        stereo = self._layoutEntry(cliId, STEREO_LAYOUT_KEYS) or {}
        multi = self._layoutEntry(cliId, MULTI_LAYOUT_KEYS) or {}
        self.cliVolStereoAdj[cliId] = stereo.get("level", 0)
        self.cliVolMultiAdj[cliId] = multi.get("level", 0)

    def setLevelForLayout(self, cliId, layoutKeys, level):
        """Set a client's layout level, in wire volume steps.

        Writes the layouts dict, because that is what getVolume reads, then
        refreshes the snapshots. Writing only the snapshot leaves the slider
        with no audible effect.

        Returns True if a layout entry was found and written.
        """
        entry = self._layoutEntry(cliId, layoutKeys)
        if entry is None:
            return False
        entry["level"] = int(level)
        self._refreshVolAdjSnapshots(cliId)
        return True

    def setActiveLayout(self, layoutName):
        """Switch to a new layout. Returns True if changed."""
        if layoutName == self.activeLayout:
            return False
        self.activeLayout = layoutName
        return True

    def get_effective_volume(self, cli_id: int) -> int:
        """Get resolved volume for a client, applying both mute layers."""
        if self.temporary_mute:
            return 0
        if self.scene_mute.get(cli_id, False):
            return 0
        # Client not mapped in active layout → silence
        if self.getChannelForLayout(cli_id, self.activeLayout) is None:
            return 0
        return self.getVolume(cli_id)

    def scene_mute_toggle(self, cli_ids: list) -> None:
        """Toggle scene mute for a list of clients (sync-then-toggle).

        If any client in the list is unmuted, mute all.
        If all are already muted, unmute all.
        """
        any_unmuted = any(not self.scene_mute.get(cid, False) for cid in cli_ids)
        new_state = bool(any_unmuted)
        for cid in cli_ids:
            self.scene_mute[cid] = new_state
        self._save_scene_state()
        self.volumeCallback()

    def scene_mute_set(self, cli_ids: list, mute: bool) -> None:
        """Explicitly set scene mute state for a list of clients."""
        for cid in cli_ids:
            self.scene_mute[cid] = mute
        self._save_scene_state()
        self.volumeCallback()

    def set_groups(self, groups: list) -> None:
        """Update group membership. groups is a list of lists of client IDs."""
        self.groups = groups
        self._save_scene_state()

    def setVolumeMode(self, activeChannels):
        self.activeChannels = activeChannels

    def getLatency(self, cliId):
        lat = self.latency + self.cliLatencyOffset[cliId]
        return lat

    def set_latency(self, latency_us: int) -> None:
        """Set the fleet latency and write it to txConfig.yaml.

        Written back so the value a user sets is the value TX comes up with after
        a restart; otherwise the file silently disagrees with the running system.
        Only the ``latency_us:`` line is edited, so comments survive. The write
        goes to a temporary file that replaces the real one, so a failure part
        way cannot leave a truncated config. A symlinked config is followed and
        its target updated, never replaced by a plain file.

        Args:
            latency_us: The new latency in microseconds.

        Raises:
            ValueError: If latency_us is not an int in the accepted range.
            OSError: If the config file cannot be read or written. The in-memory
                value is left unchanged in that case.
        """
        if isinstance(latency_us, bool) or not isinstance(latency_us, int):
            raise ValueError("latency_us must be an integer, got {!r}".format(latency_us))
        if not LATENCY_US_MIN <= latency_us <= LATENCY_US_MAX:
            raise ValueError("latency_us {} outside {}..{}".format(
                latency_us, LATENCY_US_MIN, LATENCY_US_MAX))

        path = os.path.realpath(self.configFile)
        with open(path) as f:
            text = f.read()
        updated = set_top_level_scalar(text, "latency_us", str(latency_us))
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write(updated)
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
        self.latency = latency_us

    def _load_scene_state(self) -> None:
        """Load persisted scene state (groups + scene_mute) from JSON, by client name."""
        self._scene_saved_mute = {}
        self._scene_saved_groups = []
        try:
            with open(self._scene_state_file, "r") as f:
                data = json.load(f)
            (self.scene_mute, self.groups, self._scene_saved_mute,
             self._scene_saved_groups, legacy) = scene_state_from_file(
                data, list(self.cliNames))
            print("Loaded scene state from: " + self._scene_state_file)
            if legacy:
                # Index keys are only meaningful against the client list they were
                # written with; read them against today's and convert at once, so a
                # later change to the enabled set cannot reinterpret them.
                print("Scene state was keyed by client index; converted to names: "
                      + ", ".join(n for n, m in self._scene_saved_mute.items() if m)
                      + " muted")
                self._save_scene_state()
        except FileNotFoundError:
            pass
        except Exception as e:
            print("Failed loading scene state: {}".format(e))

    def _save_scene_state(self) -> None:
        """Persist scene state (groups + scene_mute) to JSON, keyed by client name."""
        data = scene_state_to_file(
            self.scene_mute, self.groups, list(self.cliNames),
            getattr(self, "_scene_saved_mute", {}),
            getattr(self, "_scene_saved_groups", []))
        self._scene_saved_mute = dict(data["sceneMute"])
        self._scene_saved_groups = [list(g) for g in data["groups"]]
        try:
            with open(self._scene_state_file, "w") as f:
                json.dump(data, f)
        except Exception as e:
            print("Failed saving scene state: {}".format(e))
