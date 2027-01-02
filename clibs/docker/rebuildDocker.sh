#!/usr/bin/env bash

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

# Rebuild thin Docker images for nimRumPkg C library cross-compilation
# Requires base images: ghcr.io/abtaudio/nimrum-cc-arm64, ghcr.io/abtaudio/nimrum-cc-armv7
# These are pulled automatically from ghcr.io on first build.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

docker build --platform linux/arm64  -t nimrumpkg-arm64 -f "$SCRIPT_DIR/arm64.Dockerfile" "$PKG_DIR"
docker build --platform linux/arm/v7 -t nimrumpkg-armv7 -f "$SCRIPT_DIR/armv7.Dockerfile" "$PKG_DIR"
