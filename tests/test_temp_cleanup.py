"""Post-review cleanup: temp PNG / crop files are removed on failure paths."""
import glob
import os
import types

import pytest

from test_fault_matrix import (FakeFreeze, FakeLoop, args, make_menu_cls, snap)

REAL_PICK = None


class Pix:
    """Pixbuf stand-in whose savev() succeeds, returns False, or raises."""

    def __init__(self, mode="ok"):
        self.mode = mode

    def get_width(self):
        return 1920

    def get_height(self):
        return 1080

    def new_subpixbuf(self, *a):
        return self

    def savev(self, dest, *a):
        with open(dest, "wb") as f:
            f.write(b"partial")
        if self.mode == "raise":
            raise RuntimeError("save failed")
        return self.mode != "false"


def leftovers(cm, pattern):
    return glob.glob(os.path.join(cm.RUNTIME, pattern))


@pytest.mark.parametrize("mode", ["false", "raise"])
def test_frozen_png_failure_removes_file(cm, mode):
    before = leftovers(cm, "capture-menu-freeze-*")
    assert cm.frozen_png(Pix(mode)) is None
    assert leftovers(cm, "capture-menu-freeze-*") == before


def test_frozen_png_success_keeps_file(cm):
    dest = cm.frozen_png(Pix("ok"))
    assert dest and os.path.exists(dest)
    os.remove(dest)


@pytest.mark.parametrize("mode", ["false", "raise"])
def test_crop_frozen_reports_save_failure(cm, tmp_path, mode):
    out = {"rect": {"x": 0, "y": 0, "width": 1920, "height": 1080}}
    assert cm.crop_frozen(Pix(mode), out, (10, 10, 100, 100), str(tmp_path / "c.png")) is False
    assert cm.crop_frozen(Pix("ok"), out, (10, 10, 100, 100), str(tmp_path / "c.png")) is True


def test_run_frozen_shot_removes_image_when_spawn_raises(cm, monkeypatch, tmp_path):
    img = tmp_path / "shot.png"
    img.write_bytes(b"png")

    def boom(*a, **k):
        raise OSError("swappy missing")
    monkeypatch.setattr(cm.subprocess, "Popen", boom)
    with pytest.raises(OSError):
        cm.run_frozen_shot("shot-screen", str(img), False)
    assert not img.exists()


def test_run_frozen_shot_unlinks_image_right_after_spawn(cm, monkeypatch, tmp_path):
    img = tmp_path / "shot.png"
    img.write_bytes(b"png")
    calls = []

    def fake_popen(argv, stdin=None, **kw):
        calls.append((list(argv), stdin.read(), os.path.exists(img)))
        return None
    monkeypatch.setattr(cm.subprocess, "Popen", fake_popen)
    cm.run_frozen_shot("shot-screen", str(img), False)
    assert calls == [(["swappy", "-f", "-"], b"png", True)]   # readable while spawning
    assert not img.exists()                                   # unlinked right after


@pytest.fixture
def area_env(cm, monkeypatch):
    FakeFreeze.instances = []
    monkeypatch.delenv("CAPTURE_MENU_NO_FREEZE", raising=False)
    monkeypatch.setattr(cm.sys, "argv", ["capture-menu.py"])
    monkeypatch.setattr(cm, "Freeze", FakeFreeze)
    monkeypatch.setattr(cm, "watch_freeze_presented", lambda f, g: None)
    monkeypatch.setattr(cm, "wait_menu_gone", lambda w: None)
    monkeypatch.setattr(cm, "pin_output", lambda: snap(cm))
    monkeypatch.setattr(cm, "grab_output", lambda name: Pix("ok"))
    monkeypatch.setattr(cm, "on_output", lambda o, g: True)
    monkeypatch.setattr(cm.GLib, "MainLoop", FakeLoop)
    monkeypatch.setattr(cm.GLib, "timeout_add", lambda *a: 999)
    monkeypatch.setattr(cm.GLib, "source_remove", lambda sid: True)
    monkeypatch.setattr(cm, "signal_add", lambda *a: 500)

    def choose(menu):
        menu.chosen = "shot-area"
    monkeypatch.setattr(cm, "Menu", make_menu_cls(cm, on_run=choose))
    monkeypatch.setattr(cm, "select_area", lambda: (10, 10, 100, 100))
    cm._PRE.update(proc=None, output=None)
    yield
    cm._PRE.update(proc=None, output=None)


@pytest.mark.parametrize("failure", ["false", "raise"])
def test_area_crop_failure_leaves_no_crop_file(cm, area_env, monkeypatch, failure):
    before = leftovers(cm, "capture-menu-crop-*")
    if failure == "raise":
        def bad(*a):
            raise RuntimeError("crop failed")
        monkeypatch.setattr(cm, "crop_frozen", bad)
    else:
        monkeypatch.setattr(cm, "crop_frozen", lambda *a: False)
    shots = []
    monkeypatch.setattr(cm, "run_frozen_shot", lambda *a: shots.append(a))
    assert cm.run_session(args()) == 0
    assert shots == []
    assert leftovers(cm, "capture-menu-crop-*") == before


def test_area_crop_success_hands_crop_to_shot(cm, area_env, monkeypatch):
    monkeypatch.setattr(cm, "crop_frozen", lambda *a: True)
    shots = []
    monkeypatch.setattr(cm, "run_frozen_shot", lambda eid, img, dry: shots.append(img))
    assert cm.run_session(args()) == 0
    assert len(shots) == 1 and "capture-menu-crop-" in shots[0]
