"""Priority 3: output identity preservation (pinned OutputSnapshot)."""
import dataclasses
import json
import types

import pytest


def out(name, x=0, focused=False, w=1920, h=1080, scale=1.0):
    return {"name": name, "active": True, "focused": focused, "scale": scale,
            "rect": {"x": x, "y": 0, "width": w, "height": h},
            "current_mode": {"width": w, "height": h}}


class FakeProc:
    returncode = 0

    def __init__(self):
        self.killed = False

    def communicate(self, timeout=None):
        return b"", 0

    def kill(self):
        self.killed = True


@pytest.fixture
def sway(cm, monkeypatch):
    """Fake swaymsg output list that tests can change to simulate focus moves."""
    state = {"outs": [out("DP-1", focused=True), out("HDMI-A-1", x=1920)], "calls": 0}

    def fake_run(cmd, *a, **k):
        assert cmd[:3] == ["swaymsg", "-t", "get_outputs"]
        state["calls"] += 1
        return types.SimpleNamespace(stdout=json.dumps(state["outs"]), returncode=0)
    monkeypatch.setattr(cm.subprocess, "run", fake_run)
    monkeypatch.delenv("CAPTURE_MENU_NO_FREEZE", raising=False)
    monkeypatch.setattr(cm, "_early_toggle_closes", lambda: False)
    # the module was imported with --list, which skips the early grab
    monkeypatch.setattr(cm.sys, "argv", ["capture-menu.py"])
    cm._PRE.update(proc=None, path=None, output=None)
    yield state
    cm._PRE.update(proc=None, path=None, output=None)


def move_focus(state, name):
    state["outs"] = [dict(o, focused=(o["name"] == name)) for o in state["outs"]]


def test_snapshot_is_immutable_and_built_from_sway(cm):
    snap = cm.OutputSnapshot.from_sway(out("DP-1", x=10, w=2560, h=1080, scale=1.5))
    assert (snap.name, snap.width, snap.height, snap.scale, snap.x, snap.y) == \
        ("DP-1", 2560, 1080, 1.5, 10, 0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        snap.name = "DP-2"
    assert snap["name"] == "DP-1" and snap.get("rect")["width"] == 2560


def test_early_grab_uses_pinned_output_for_grim(cm, sway, monkeypatch):
    calls = []

    def fake_popen(cmd, **k):
        calls.append(cmd)
        return FakeProc()
    monkeypatch.setattr(cm.subprocess, "Popen", fake_popen)
    cm._start_early_grab()
    assert calls == [["grim", "-t", "ppm", "-o", "DP-1", "-"]]
    assert isinstance(cm._PRE["output"], cm.OutputSnapshot)
    assert cm._PRE["output"].name == "DP-1"


def test_focus_change_after_acquisition_keeps_pinned_output(cm, sway, monkeypatch):
    grim_calls, freeze_outputs = [], []

    def fake_popen(cmd, **k):
        grim_calls.append(cmd)
        return FakeProc()
    monkeypatch.setattr(cm.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(cm, "ppm_pixbuf", lambda data: object())   # pretend a frame
    monkeypatch.setattr(cm, "grab_output",
                        lambda name: grim_calls.append(["grim", "-t", "ppm", "-o", name, "-"]))

    cm._start_early_grab()                      # acquisition on DP-1
    pinned = cm._PRE["output"]
    move_focus(sway, "HDMI-A-1")                # focus moves before presentation

    # run the real session up to presentation; stop before any GTK window
    class StopHere(BaseException):   # not swallowed by the freeze try/except
        pass

    def fake_freeze(pixbuf, output_name):
        freeze_outputs.append(output_name.name)
        raise StopHere()
    monkeypatch.setattr(cm, "Freeze", fake_freeze)
    monkeypatch.setattr(cm, "freeze_lift", lambda f: None)
    args = types.SimpleNamespace(dry_run=True, list=False, close_after=0,
                                 daemon=False, no_daemon=True)
    with pytest.raises(StopHere):
        cm.run_session(args)

    assert grim_calls == [["grim", "-t", "ppm", "-o", "DP-1", "-"]]
    assert freeze_outputs == ["DP-1"]
    assert pinned.name == "DP-1"
    assert sway["calls"] == 1, "focused output was queried again mid-session"


def test_no_early_grab_pins_once_at_session_start(cm, sway, monkeypatch):
    grabbed, freeze_outputs = [], []
    monkeypatch.setattr(cm, "grab_output", lambda name: grabbed.append(name) or object())

    class StopHere(BaseException):   # not swallowed by the freeze try/except
        pass

    def fake_freeze(pixbuf, output_name):
        freeze_outputs.append(output_name.name)
        move_focus(sway, "HDMI-A-1")
        raise StopHere()
    monkeypatch.setattr(cm, "Freeze", fake_freeze)
    monkeypatch.setattr(cm, "freeze_lift", lambda f: None)
    args = types.SimpleNamespace(dry_run=True, list=False, close_after=0,
                                 daemon=False, no_daemon=True)
    with pytest.raises(StopHere):
        cm.run_session(args)
    assert grabbed == ["DP-1"] and freeze_outputs == ["DP-1"]
    assert sway["calls"] == 1


def test_same_size_outputs_distinguished_by_name(cm, sway):
    a = cm.OutputSnapshot.from_sway(out("DP-1", w=1920, h=1080))
    b = cm.OutputSnapshot.from_sway(out("HDMI-A-1", x=1920, w=1920, h=1080))
    assert (a.width, a.height) == (b.width, b.height)
    assert a != b and a.name != b.name
    move_focus(sway, "HDMI-A-1")
    assert cm.focused_output() == b
    move_focus(sway, "DP-1")
    assert cm.focused_output() == a


def test_crop_bounds_use_pinned_snapshot(cm):
    snap = cm.OutputSnapshot.from_sway(out("HDMI-A-1", x=1920))
    assert cm.on_output(snap, (2000, 10, 100, 100))
    assert not cm.on_output(snap, (10, 10, 100, 100))



# --- GDK monitor mapping ---------------------------------------------------

class FakeMonitor:
    def __init__(self, x, y, w, h, connector=None, model="Some Model"):
        self._g = types.SimpleNamespace(x=x, y=y, width=w, height=h)
        self._connector = connector
        self._model = model
        if connector is not None:
            self.get_connector = lambda: self._connector

    def get_geometry(self):
        return self._g

    def get_model(self):
        return self._model


class FakeDisplay:
    def __init__(self, mons):
        self.mons = mons

    def get_n_monitors(self):
        return len(self.mons)

    def get_monitor(self, i):
        return self.mons[i]


def snap(cm, name, x, y=0, w=1920, h=1080):
    return cm.OutputSnapshot(name=name, width=w, height=h, scale=1.0, x=x, y=y)


def test_same_size_monitors_match_by_position(cm):
    left, right = FakeMonitor(0, 0, 1920, 1080), FakeMonitor(1920, 0, 1920, 1080)
    d = FakeDisplay([left, right])
    assert cm.match_gdk_monitor(d, snap(cm, "DP-1", 0)) is left
    assert cm.match_gdk_monitor(d, snap(cm, "HDMI-A-1", 1920)) is right


def test_model_name_is_not_identity(cm):
    # her monitor: sway name DP-2, GDK model "LG ULTRAWIDE"
    m = FakeMonitor(0, 0, 2560, 1080, model="LG ULTRAWIDE")
    assert cm.match_gdk_monitor(FakeDisplay([m]), snap(cm, "DP-2", 0, w=2560, h=1080)) is m
    other = FakeMonitor(0, 0, 1920, 1080, model="DP-2")
    assert cm.match_gdk_monitor(FakeDisplay([other]), snap(cm, "DP-2", 0)) is other


def test_mirrored_outputs_are_ambiguous(cm):
    d = FakeDisplay([FakeMonitor(0, 0, 1920, 1080), FakeMonitor(0, 0, 1920, 1080)])
    assert cm.match_gdk_monitor(d, snap(cm, "DP-1", 0)) is None


def test_connector_match_wins_when_geometry_overlaps(cm):
    a = FakeMonitor(0, 0, 1920, 1080, connector="DP-1")
    b = FakeMonitor(0, 0, 1920, 1080, connector="HDMI-A-1")
    d = FakeDisplay([a, b])
    assert cm.match_gdk_monitor(d, snap(cm, "HDMI-A-1", 0)) is b
    assert cm.match_gdk_monitor(d, snap(cm, "DP-1", 0)) is a


def test_rounding_tolerance_only_when_no_exact_match(cm):
    exact = FakeMonitor(1920, 0, 1536, 864)
    near = FakeMonitor(1921, 0, 1536, 864)
    assert cm.match_gdk_monitor(FakeDisplay([near, exact]), snap(cm, "DP-3", 1920, w=1536, h=864)) is exact
    assert cm.match_gdk_monitor(FakeDisplay([near]), snap(cm, "DP-3", 1920, w=1536, h=864)) is near


def test_no_match_or_no_display_returns_none(cm):
    d = FakeDisplay([FakeMonitor(0, 0, 1920, 1080)])
    assert cm.match_gdk_monitor(d, snap(cm, "DP-9", 5000)) is None
    assert cm.match_gdk_monitor(None, snap(cm, "DP-1", 0)) is None
    assert cm.match_gdk_monitor(d, None) is None
    assert cm.match_gdk_monitor(FakeDisplay([]), snap(cm, "DP-1", 0)) is None
