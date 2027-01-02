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

"""Tests for the device-declared update method and deploy dispatch.

Two behaviours are load-bearing and easy to regress:

- A device that declares an update method nobody can handle must be SKIPPED, not
  failed. Counting it as a failure would make a fleet deploy end in a red line on
  every single run, which teaches people to ignore red lines.
- A device that declares nothing must stay deployable. A device whose library does not
  report the field reports zero, and the default is the only thing keeping it in the
  fleet.
"""

import os
import sys

import pytest

from nimRum.common import nimRumFleetDeploy as fd
from nimRum.tx_fleet.device_registry import (
    DEFAULT_UPDATE_METHOD,
    UPDATE_IMAGE_PULL,
    UPDATE_WHEEL,
    DeviceRegistry,
)

SCRIPT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts",
)
sys.path.insert(0, SCRIPT_DIR)

import deploy  # noqa: E402


@pytest.fixture
def deployers():
    """Isolate the module-level deployer table so tests cannot leak into each other."""
    saved = dict(fd._DEPLOYERS)
    yield fd._DEPLOYERS
    fd._DEPLOYERS.clear()
    fd._DEPLOYERS.update(saved)


def _status(hostname: str, update_methods: int = 0) -> dict:
    """A minimal TX status dict carrying one seen device."""
    dev = {
        "hostName": hostname,
        "ipAddr": "192.0.2.14",
        "sshUser": "pi",
        "roles": 0x01,
        "isConfigured": 1,
        "libVersion": "3.8.0",
        "lastSeenNs": 1,
    }
    if update_methods:
        dev["updateMethods"] = update_methods
    return {"seenDevices": [dev]}


class TestRegistryReporting:

    def test_declared_method_is_persisted(self, tmp_path):
        reg = DeviceRegistry(str(tmp_path / "devices.yaml"))
        reg.update_from_status(_status("spkr4", UPDATE_IMAGE_PULL))
        assert reg.get("spkr4")["update_methods"] == ["image_pull"]
        assert reg.get_update_methods("spkr4") == ["image_pull"]

    def test_silence_is_not_stored_but_still_defaults(self, tmp_path):
        """A device reporting nothing must not acquire a fabricated entry."""
        reg = DeviceRegistry(str(tmp_path / "devices.yaml"))
        reg.update_from_status(_status("spkr4"))
        assert "update_methods" not in reg.get("spkr4")
        assert reg.get_update_methods("spkr4") == [DEFAULT_UPDATE_METHOD]

    def test_unknown_device_defaults(self, tmp_path):
        reg = DeviceRegistry(str(tmp_path / "devices.yaml"))
        assert reg.get_update_methods("never-seen") == [DEFAULT_UPDATE_METHOD]

    def test_method_is_replaced_not_accumulated(self, tmp_path):
        """Unlike roles, which are OR-ed: a changed update path must not keep the old."""
        reg = DeviceRegistry(str(tmp_path / "devices.yaml"))
        reg.update_from_status(_status("spkr4", UPDATE_WHEEL))
        assert reg.get_update_methods("spkr4") == ["wheel"]
        reg.update_from_status(_status("spkr4", UPDATE_IMAGE_PULL))
        assert reg.get_update_methods("spkr4") == ["image_pull"]

    def test_change_marks_dirty_so_it_reaches_the_file(self, tmp_path):
        """deploy.py reads the file, so a new value that never gets saved is invisible."""
        path = tmp_path / "devices.yaml"
        reg = DeviceRegistry(str(path))
        reg.update_from_status(_status("spkr4", UPDATE_IMAGE_PULL))
        reg.save()
        assert "image_pull" in path.read_text()


class TestDispatch:

    def test_unhandled_method_is_skipped_not_failed(self, deployers):
        devs = [{"hostname": "spkr9", "target": "spkr9",
                 "update_methods": ["something_else"]}]
        results = fd.deploy_fleet(wheel_paths=[], devices=devs, ssh_opts=[])
        assert results["spkr9"]["skipped"] is True
        assert "something_else" in results["spkr9"]["reason"]
        assert "error" not in results["spkr9"]

    def test_declared_default_uses_the_wheel_handler(self, deployers, monkeypatch):
        seen = {}

        def fake_single(target, wheel_paths, ssh_opts, restart=True, with_deps=False):
            seen["target"] = target
            return {"ok": True, "version": "9.9.9"}

        monkeypatch.setattr(fd, "deploy_single_device", fake_single)
        fd.register_deployer(fd.DEFAULT_UPDATE_METHOD, fd._deploy_wheel_method)

        devs = [{"hostname": "spkr4", "target": "pi@192.0.2.14",
                 "update_methods": ["wheel"]}]
        results = fd.deploy_fleet(wheel_paths=["x.whl"], devices=devs, ssh_opts=[])
        assert results["spkr4"]["ok"] is True
        assert seen["target"] == "pi@192.0.2.14"

    def test_absent_declaration_still_deploys(self, deployers, monkeypatch):
        monkeypatch.setattr(
            fd, "deploy_single_device",
            lambda **kw: {"ok": True},
        )
        fd.register_deployer(fd.DEFAULT_UPDATE_METHOD, fd._deploy_wheel_method)
        devs = [{"hostname": "spkr4", "target": "spkr4"}]
        results = fd.deploy_fleet(wheel_paths=[], devices=devs, ssh_opts=[])
        assert results["spkr4"]["ok"] is True

    def test_registered_handler_is_used_for_its_method(self, deployers):
        fd.register_deployer("image_pull", lambda dev, ctx: {"ok": True, "via": "pull"})
        devs = [{"hostname": "spkr9", "target": "spkr9",
                 "update_methods": ["image_pull"]}]
        results = fd.deploy_fleet(wheel_paths=[], devices=devs, ssh_opts=[])
        assert results["spkr9"] == {"ok": True, "via": "pull"}

    def test_raising_handler_does_not_take_the_fleet_down(self, deployers):
        def boom(dev, ctx):
            raise RuntimeError("handler exploded")

        fd.register_deployer("image_pull", boom)
        fd.register_deployer("other", lambda dev, ctx: {"ok": True})
        devs = [
            {"hostname": "spkr9", "target": "spkr9", "update_methods": ["image_pull"]},
            {"hostname": "spkr8", "target": "spkr8", "update_methods": ["other"]},
        ]
        results = fd.deploy_fleet(wheel_paths=[], devices=devs, ssh_opts=[])
        assert "handler exploded" in results["spkr9"]["error"]
        assert results["spkr8"]["ok"] is True

    def test_first_declared_method_with_a_handler_wins(self, deployers):
        fd.register_deployer("second", lambda dev, ctx: {"ok": True, "via": "second"})
        devs = [{"hostname": "spkr9", "target": "spkr9",
                 "update_methods": ["first", "second"]}]
        results = fd.deploy_fleet(wheel_paths=[], devices=devs, ssh_opts=[])
        assert results["spkr9"]["via"] == "second"


class TestDeployScriptPlumbing:

    def test_update_methods_reach_the_device_dict(self, monkeypatch):
        """deploy.py reads the registry file, so the field must survive the hop."""
        registry = {
            "devices": {
                "spkr4": {"ip": "192.0.2.14", "ssh_user": "pi", "roles": ["rx"]},
                "spkr9": {"ip": "192.0.2.19", "ssh_user": "pi", "roles": ["rx"],
                          "update_methods": ["image_pull"]},
            },
        }
        monkeypatch.setattr(deploy, "fetch_device_registry_from_tx",
                            lambda *a, **kw: registry)
        devices = deploy.get_devices_from_tx("tx", [])
        by_name = {d["hostname"]: d for d in devices}
        assert by_name["spkr9"]["update_methods"] == ["image_pull"]
        assert by_name["spkr4"]["update_methods"] == []


class TestExternalLoading:

    def test_missing_module_is_warned_not_fatal(self, deployers, monkeypatch):
        monkeypatch.setenv(fd.DEPLOYER_MODULES_ENV, "no_such_module_xyz")
        fd.load_external_deployers()  # must not raise
        assert fd.DEFAULT_UPDATE_METHOD in fd.registered_deployers()
