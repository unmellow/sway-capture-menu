"""Headless test setup for capture-menu.py.

The script does its client hand-off at import time, so it is imported with
"--list" in sys.argv (skips the helper socket and the early screen grab) and
with a private XDG_RUNTIME_DIR, so nothing touches the live helper, its socket
or the pid file. No GTK window is ever shown.
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

import pytest

# Never let a test open a GTK window on the user's screen: hide the display
# before GTK is imported. Tests must also be run with
#   env -u WAYLAND_DISPLAY -u DISPLAY
for _v in ("WAYLAND_DISPLAY", "DISPLAY"):
    os.environ.pop(_v, None)
os.environ["WAYLAND_DISPLAY"] = "capture-menu-test-none"

SCRIPT = Path(__file__).resolve().parent.parent / "capture-menu.py"


@pytest.fixture(scope="session")
def runtime_dir():
    d = tempfile.mkdtemp(prefix="capture-menu-test-")
    os.environ["XDG_RUNTIME_DIR"] = d
    return d


@pytest.fixture(scope="session")
def cm(runtime_dir):
    sys.argv = [str(SCRIPT), "--list"]
    os.environ["CAPTURE_MENU_NO_HELPER"] = "1"
    spec = importlib.util.spec_from_file_location("capture_menu", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._PRE["proc"] is None and not mod._CLIENT
    return mod


@pytest.fixture(autouse=True)
def fresh_session(cm):
    cm._SESSION.clear()
    cm._SESSION["open"] = False
    yield
    cm._SESSION.clear()
    cm._SESSION["open"] = False
