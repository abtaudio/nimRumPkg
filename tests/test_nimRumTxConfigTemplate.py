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

"""First start without a txConfig.yaml writes the shipped example as a template."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nimRum.tx.nimRumTxCfg import _createConfigTemplate  # noqa: E402

EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "nimRum", "txConfig.yaml")


def test_template_is_the_shipped_example(tmp_path):
    # Arrange
    target = tmp_path / "nimRum" / "txConfig.yaml"

    # Act
    _createConfigTemplate(str(target), EXAMPLE)

    # Assert: directory created, content identical to the example
    with open(EXAMPLE) as f:
        assert target.read_text() == f.read()


def test_existing_file_is_never_overwritten(tmp_path):
    # Arrange
    target = tmp_path / "txConfig.yaml"
    target.write_text("nimRumTXConfig: {}\n")

    # Act
    _createConfigTemplate(str(target), EXAMPLE)

    # Assert
    assert target.read_text() == "nimRumTXConfig: {}\n"
