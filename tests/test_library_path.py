"""Tests for how the connector sets LD_LIBRARY_PATH for programs it starts.

In a PyInstaller build, child processes would otherwise inherit the bundle's library
path, and system tools (hostnamectl, run by robot-server for GET /health) load the
bundle's libraries instead of their own.
"""

import os
import sys

from unitelabs.opentrons_ot2 import _restore_library_path_for_child_processes


def test_library_path_is_left_alone_when_not_frozen(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/some/path")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/other/path")

    _restore_library_path_for_child_processes()

    assert os.environ["LD_LIBRARY_PATH"] == "/some/path"


def test_frozen_build_puts_back_the_original_library_path(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/var/sila2_ot2/releases/abc/connector")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/local/lib")

    _restore_library_path_for_child_processes()

    assert os.environ["LD_LIBRARY_PATH"] == "/usr/local/lib"


def test_frozen_build_clears_the_library_path_when_there_was_none(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/var/sila2_ot2/releases/abc/connector")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)

    _restore_library_path_for_child_processes()

    assert "LD_LIBRARY_PATH" not in os.environ
