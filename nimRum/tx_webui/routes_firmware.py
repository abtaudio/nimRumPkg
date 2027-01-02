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

"""Firmware artifact serving for devices that update by pulling an image.

Some devices cannot take a Python wheel over ssh because they run firmware with no
Python environment. Those devices declare an update method of ``image_pull`` in their
discovery ping, and fetch a whole image from TX instead. This module is the TX half:
a manifest describing the current image for a given device, and the image itself.

The wire format is a deliberately frozen contract. A device that has been powered off for
a year must be able to update in one step, so the manifest stays a tiny line-based
key=value document rather than JSON — small enough to never need a breaking change, and
parseable by small firmware with no library and no heap. Do not add required fields.

Layout on TX::

    <firmware_dir>/<device>/image.bin

Security note: these endpoints are unauthenticated and serve over plain HTTP, matching
how the rest of the local API works. That is integrity-only — a device verifies the
SHA-256 it is given, which detects corruption and truncation but not a host impersonating
TX. Image authenticity wants a signature the device checks against a compiled-in public
key; until that exists, treat this as safe only on a trusted network.
"""

import hashlib
import os
from pathlib import Path

from flask import Blueprint, Response, abort, jsonify, send_file

firmware_bp = Blueprint("firmware", __name__)

DEFAULT_FIRMWARE_DIR = "/root/nimRum/firmware"
IMAGE_NAME = "image.bin"

# Cache digests by (path, mtime, size) so a device retrying does not re-hash a ~1 MB
# image on every request, while a republished image is still picked up immediately.
_digest_cache: dict[tuple[str, int, int], str] = {}


def _firmware_dir() -> Path:
    """Root of the per-device firmware tree."""
    return Path(os.environ.get("NIMRUM_FIRMWARE_DIR", DEFAULT_FIRMWARE_DIR))


def _safe_device(device: str) -> str:
    """Validate a device name used as a path component.

    Rejects anything that is not a plain name, which is what stops ``..`` or an absolute
    path from escaping the firmware directory.
    """
    if not device or not all(c.isalnum() or c in "-_" for c in device):
        abort(400, "invalid device name")
    return device


def _image_path(device: str) -> Path:
    path = _firmware_dir() / _safe_device(device) / IMAGE_NAME
    if not path.is_file():
        abort(404, f"no image published for {device}")
    return path


def _sha256_of(path: Path) -> str:
    """Hex digest of a file, cached on (path, mtime, size)."""
    st = path.stat()
    key = (str(path), int(st.st_mtime), st.st_size)
    cached = _digest_cache.get(key)
    if cached:
        return cached

    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            digest.update(chunk)
    hexdigest = digest.hexdigest()
    _digest_cache.clear()  # only ever one image per device matters
    _digest_cache[key] = hexdigest
    return hexdigest


@firmware_bp.route("/api/firmware/<device>/manifest")
def api_firmware_manifest(device: str) -> Response:
    """Describe the image currently published for a device.

    Returns ``text/plain`` with one ``key=value`` per line: ``image``, ``size``,
    ``sha256``. Field names are a frozen contract — see the module docstring.
    """
    path = _image_path(device)
    body = (
        f"image=/api/firmware/{device}/image\n"
        f"size={path.stat().st_size}\n"
        f"sha256={_sha256_of(path)}\n"
    )
    return Response(body, mimetype="text/plain")


@firmware_bp.route("/api/firmware/<device>/image")
def api_firmware_image(device: str):
    """Serve the published image for a device."""
    path = _image_path(device)
    return send_file(str(path), mimetype="application/octet-stream",
                     as_attachment=False, conditional=True)


@firmware_bp.route("/api/firmware/<device>/update", methods=["POST"])
def api_firmware_update(device: str):
    """Ask a device to fetch its published image and reboot into it.

    This is the remote half of an image_pull update. Without it the only trigger is
    power-cycling the device by hand, which is not something a deploy script or a UI
    button can do.

    The request is handed to the TX process, which carries it to the device in the
    encrypted, per-client server header. TX only asks: the device decides whether it
    can honour the command, verifies the image digest itself, and keeps its own
    rollback and health-confirm gates. A device whose firmware predates the command
    simply ignores it, so this returns "sent", not "updated" - confirm by polling
    the device afterwards.

    Returns 404 if no image is published for the device, because triggering an update
    with nothing to fetch would reboot it for no reason.
    """
    from nimRum.tx_webui.app import _get_tx_status, _send_tx_command

    name = _safe_device(device)

    path = _image_path(name)
    if not path.is_file():
        abort(404, description=f"no image published for {name}")

    status = _get_tx_status()
    if not status:
        abort(503, description="TX is not responding")

    index = None
    for i, client in enumerate(status.get("clients", [])):
        if client.get("name") == name:
            index = i
            break
    if index is None:
        abort(404, description=f"{name} is not a known client")

    reply = _send_tx_command({"cmd": "triggerImagePull", "cliId": index})
    if reply is None:
        abort(503, description="TX did not acknowledge the command")
    if "error" in reply:
        abort(400, description=str(reply["error"]))

    return jsonify({
        "device": name,
        "cliId": index,
        "sent": True,
        "sha256": _sha256_of(path),
    })
