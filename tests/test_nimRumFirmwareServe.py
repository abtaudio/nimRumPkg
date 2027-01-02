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

"""Tests for the firmware artifact endpoints.

These serve whole images to devices that cannot take a wheel over ssh. Three things are
load-bearing and easy to regress:

- The manifest field names are a FROZEN contract. A device that has been powered off for
  a year must update in one step, which only works if TX still speaks the format that
  device was built against. A test that pins the field names is the cheapest way to make
  a breaking change fail loudly instead of silently bricking an old unit.
- The device name is a path component, so traversal must be rejected.
- The SHA-256 must be of the bytes actually served, or the device's verification is
  theatre.
"""

import hashlib
import os

import pytest
from flask import Flask

from nimRum.tx_webui.routes_firmware import firmware_bp


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A test client with an isolated firmware tree holding one published image."""
    monkeypatch.setenv("NIMRUM_FIRMWARE_DIR", str(tmp_path))
    dev = tmp_path / "spkr61"
    dev.mkdir()
    blob = os.urandom(4096)
    (dev / "image.bin").write_bytes(blob)

    app = Flask(__name__)
    app.register_blueprint(firmware_bp)
    c = app.test_client()
    c.blob = blob  # type: ignore[attr-defined]
    return c


class TestManifest:

    def test_fields_are_the_frozen_contract(self, client):
        """image, size and sha256 — renaming any of these breaks every deployed unit."""
        body = client.get("/api/firmware/spkr61/manifest").get_data(as_text=True)
        keys = {line.split("=", 1)[0] for line in body.strip().splitlines()}
        assert keys == {"image", "size", "sha256"}

    def test_values_describe_the_real_image(self, client):
        body = client.get("/api/firmware/spkr61/manifest").get_data(as_text=True)
        assert f"size={len(client.blob)}" in body
        assert f"sha256={hashlib.sha256(client.blob).hexdigest()}" in body
        assert "image=/api/firmware/spkr61/image" in body

    def test_plain_text_so_a_microcontroller_needs_no_json_parser(self, client):
        r = client.get("/api/firmware/spkr61/manifest")
        assert r.mimetype == "text/plain"

    def test_unpublished_device_is_404_not_a_broken_manifest(self, client):
        """A device must be able to tell 'nothing for me' from 'here is garbage'."""
        assert client.get("/api/firmware/spkr99/manifest").status_code == 404


class TestImage:

    def test_serves_the_exact_bytes(self, client):
        r = client.get("/api/firmware/spkr61/image")
        assert r.status_code == 200
        assert r.get_data() == client.blob

    def test_digest_matches_what_is_served(self, client):
        """The device verifies the manifest hash against the downloaded bytes, so these
        two responses have to agree or every update fails verification."""
        manifest = client.get("/api/firmware/spkr61/manifest").get_data(as_text=True)
        served = client.get("/api/firmware/spkr61/image").get_data()
        declared = [line.split("=", 1)[1] for line in manifest.strip().splitlines()
                    if line.startswith("sha256=")][0]
        assert hashlib.sha256(served).hexdigest() == declared

    def test_unpublished_device_is_404(self, client):
        assert client.get("/api/firmware/spkr99/image").status_code == 404


class TestPathSafety:

    @pytest.mark.parametrize("device", ["..", "../..", "a/b", "a;b", "a b", ""])
    def test_only_plain_names_are_accepted(self, client, device):
        """The device name is a path component; anything else must not reach the
        filesystem."""
        r = client.get(f"/api/firmware/{device}/manifest")
        assert r.status_code in (400, 404, 405), f"{device!r} returned {r.status_code}"

    def test_absolute_path_cannot_escape(self, client):
        assert client.get("/api/firmware/%2fetc%2fpasswd/manifest").status_code in (
            400, 404,
        )


class TestDigestCache:

    def test_republished_image_gets_a_new_digest(self, client, tmp_path):
        """Caching must key on mtime and size, or a device would be handed the old hash
        for a new image and reject every update."""
        first = client.get("/api/firmware/spkr61/manifest").get_data(as_text=True)

        new_blob = os.urandom(5120)
        img = tmp_path / "spkr61" / "image.bin"
        img.write_bytes(new_blob)
        os.utime(img, (1, 1))  # force a different mtime

        second = client.get("/api/firmware/spkr61/manifest").get_data(as_text=True)
        assert first != second
        assert hashlib.sha256(new_blob).hexdigest() in second
