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

"""nimRum — synchronized multi-room audio over WiFi."""

try:
    from importlib.metadata import version
    __version__ = version("nimRum")
except Exception:
    __version__ = "unknown"

# Minimum compatible nimRumLib version (major.minor.patch)
#
# Raise it whenever the ctypes interface changes, not just the wire protocol:
#   * A changed function signature. An inserted positional parameter makes an
#     older .so shift every argument after it, and this gate is the only thing
#     standing between a partial deploy and garbage arguments.
#   * A changed status struct. These are out-parameters allocated on the Python
#     side, so a size disagreement is a buffer overflow rather than a misread.
# The gate catches an old .so under a new wheel. The reverse, a new .so under an
# old wheel, cannot be caught here because the old wheel carries the old
# minimum, so lib and pkg must be upgraded together.
LIB_VERSION_MIN = "3.10.0"
