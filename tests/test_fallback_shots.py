"""No-freeze / failed-grab screenshot fallbacks, launched directly (no shell)."""
import glob
import os
import types

import pytest

from test_fault_matrix import FakeFreeze, FakeLoop, args, make_menu_cls, snap

SHOTS = ["shot-screen", "shot-area", "up-screen", "up-area"]


@pytest.fixture
def no_sway(cm, monkeypatch):
    """focused_output() finds nothing unless a test says otherwise."""
    monkeypatch.setattr(cm, "focused_output", lambda: None)


@pytest.fixture
def spawned(cm, monkeypatch):
    """Record every detached launch: (argv, stdin bytes or None)."""
    calls = []

    def fake_popen(argv, stdin=None, **kw):
        data = stdin.read() if hasattr(stdin, "read") else None
        calls.append((list(argv), data))
        return types.SimpleNamespace(pid=1)
    monkeypatch.setattr(cm.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(cm.Gtk, "main_level", lambda: 0)
    return calls


@pytest.fixture
def tools(cm, monkeypatch):
    """Fake slurp and grim. state["slurp"] = (rc, stdout); records grim argv."""
    state = {"slurp": (0, "10,10 100x100\n"), "grim": [], "grim_rc": 0, "runs": []}

    def fake_run(argv, **kw):
        state["runs"].append(list(argv))
        if argv[0] == "slurp":
            rc, out = state["slurp"]
            return types.SimpleNamespace(returncode=rc, stdout=out, stderr="")
        if argv[0] == "grim":
            state["grim"].append(list(argv))
            kw["stdout"].write(b"PNGDATA")
            return types.SimpleNamespace(returncode=state["grim_rc"])
        if argv[0] == "curl":
            return types.SimpleNamespace(returncode=0, stdout="https://x0.at/abc.png\n", stderr="")
        raise AssertionError(f"unexpected run {argv}")
    monkeypatch.setattr(cm.subprocess, "run", fake_run)
    return state


def leftovers(cm):
    return sorted(glob.glob(os.path.join(cm.RUNTIME, "capture-menu-shot-*")))


def sink(cm, eid):
    return cm.UPLOAD_CMD if eid.startswith("up-") else cm.SWAPPY_CMD


def delivered(cm, spawned, eid):
    """The swappy launch, or the curl run for uploads."""
    if eid.startswith("up-"):
        return None
    return spawned


# --- fallback_shot() / run_entry() ------------------------------------------

@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_whole_output_with_pinned_snapshot(cm, no_sway, spawned, tools, eid):
    before = leftovers(cm)
    cm.run_entry(eid, False, snap(cm, "HDMI-A-1"))
    assert tools["grim"] == [["grim", "-o", "HDMI-A-1", "-"]]
    if not eid.startswith("up-"):
        assert spawned == [(cm.SWAPPY_CMD, b"PNGDATA")]
    else:
        assert ["curl", "-fsS", "-F", "file=@-;filename=.png", "https://x0.at/"] in tools["runs"]
        assert (["wl-copy", "--", "https://x0.at/abc.png"], None) in spawned
    assert leftovers(cm) == before


@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_whole_output_resolves_focused_output(cm, monkeypatch, spawned, tools, eid):
    monkeypatch.setattr(cm, "focused_output", lambda: snap(cm, "DP-2"))
    cm.run_entry(eid, False)
    assert tools["grim"] == [["grim", "-o", "DP-2", "-"]]


@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_whole_output_without_output(cm, no_sway, spawned, tools, eid):
    cm.run_entry(eid, False)
    assert tools["grim"] == [["grim", "-"]]


def test_output_name_passed_as_single_argv(cm, no_sway, spawned, tools):
    cm.run_entry("shot-screen", False, snap(cm, "odd name"))
    assert tools["grim"] == [["grim", "-o", "odd name", "-"]]


@pytest.mark.parametrize("eid", ["shot-area", "up-area"])
def test_area_selection_captured_with_grim_g(cm, no_sway, spawned, tools, eid):
    cm.run_entry(eid, False, snap(cm))
    assert ["slurp", "-d"] in tools["runs"]
    assert tools["grim"] == [["grim", "-g", "10,10 100x100", "-"]]
    if not eid.startswith("up-"):
        assert spawned == [(cm.SWAPPY_CMD, b"PNGDATA")]


@pytest.mark.parametrize("slurp", [(1, ""), (0, ""), (0, "  \n"), (1, "10,10 100x100\n")])
@pytest.mark.parametrize("eid", ["shot-area", "up-area"])
def test_area_cancel_captures_nothing(cm, no_sway, spawned, tools, eid, slurp):
    tools["slurp"] = slurp
    before = leftovers(cm)
    cm.run_entry(eid, False)
    assert tools["grim"] == []
    assert spawned == []
    assert not any(r[0] == "curl" for r in tools["runs"])
    assert leftovers(cm) == before


def test_grim_failure_leaves_no_temp_file_and_launches_nothing(cm, no_sway, spawned, tools):
    tools["grim_rc"] = 1
    before = leftovers(cm)
    cm.run_entry("shot-screen", False)
    assert spawned == []
    assert leftovers(cm) == before


@pytest.mark.parametrize("eid", SHOTS)
def test_run_entry_dry_run_prints_and_runs_nothing(cm, no_sway, spawned, tools, capsys, eid):
    cm.run_entry(eid, True)
    out = capsys.readouterr().out
    assert out.startswith(f"[dry-run] {eid}: ")
    assert ("slurp -d" in out) == eid.endswith("area")
    assert spawned == [] and tools["runs"] == []


@pytest.mark.parametrize("eid", ["rec-screen", "rec-area", "rec-window", "rec-pause",
                                 "replay-save", "replay-1min", "replay-toggle", "panel"])
def test_recorder_entries_launch_direct_argv(cm, monkeypatch, spawned, eid):
    slept = []
    monkeypatch.setattr(cm.time, "sleep", slept.append)
    cm.run_entry(eid, False)
    assert spawned == [(cm.ENTRIES[eid][6].split(), None)]
    assert spawned[0][0][0] == "gsr-ui-cli"
    assert slept == ([cm.REC_DELAY_S] if eid in ("rec-screen", "rec-area", "rec-window") else [])


def test_no_bash_or_grimshot_references(cm):
    import pathlib
    root = pathlib.Path(cm.__file__).resolve().parent
    for name in ("capture-menu.py", "PKGBUILD"):
        text = (root / name).read_text()
        assert "bash" not in text, name
        assert "grimshot" not in text, name
    assert not hasattr(cm, "run_shell")


# --- run_session() fallback paths -------------------------------------------

@pytest.fixture
def fallback_env(cm, monkeypatch):
    FakeFreeze.instances = []
    monkeypatch.setattr(cm.sys, "argv", ["capture-menu.py"])
    monkeypatch.setattr(cm, "Freeze", FakeFreeze)
    monkeypatch.setattr(cm, "watch_freeze_presented", lambda f, g: None)
    monkeypatch.setattr(cm, "wait_menu_gone", lambda w: None)
    monkeypatch.setattr(cm, "pin_output", lambda: snap(cm, "DP-1"))
    monkeypatch.setattr(cm, "focused_output", lambda: None)
    monkeypatch.setattr(cm, "grab_output", lambda name: None)      # grab failed
    monkeypatch.setattr(cm.GLib, "MainLoop", FakeLoop)
    monkeypatch.setattr(cm.GLib, "timeout_add", lambda *a: 999)
    monkeypatch.setattr(cm.GLib, "source_remove", lambda sid: True)
    monkeypatch.setattr(cm, "signal_add", lambda *a: 500)
    cm._PRE.update(proc=None, output=None)
    yield monkeypatch
    cm._PRE.update(proc=None, output=None)


def choose(cm, monkeypatch, eid):
    monkeypatch.setattr(cm, "Menu", make_menu_cls(cm, on_run=lambda m: setattr(m, "chosen", eid)))


@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_session_failed_grab_whole_output_uses_pinned_output(cm, fallback_env, spawned, tools, eid):
    choose(cm, fallback_env, eid)
    assert cm.run_session(args(dry_run=False)) == 0
    assert tools["grim"] == [["grim", "-o", "DP-1", "-"]]


@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_session_no_freeze_whole_output_uses_pinned_output(cm, fallback_env, spawned, tools, eid):
    fallback_env.setenv("CAPTURE_MENU_NO_FREEZE", "1")
    choose(cm, fallback_env, eid)
    assert cm.run_session(args(dry_run=False)) == 0
    assert tools["grim"] == [["grim", "-o", "DP-1", "-"]]


@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_session_whole_output_without_any_output(cm, fallback_env, spawned, tools, eid):
    fallback_env.setattr(cm, "pin_output", lambda: None)
    choose(cm, fallback_env, eid)
    assert cm.run_session(args(dry_run=False)) == 0
    assert tools["grim"] == [["grim", "-"]]


@pytest.mark.parametrize("eid", ["shot-area", "up-area"])
def test_session_failed_grab_area(cm, fallback_env, spawned, tools, eid):
    choose(cm, fallback_env, eid)
    assert cm.run_session(args(dry_run=False)) == 0
    assert tools["grim"] == [["grim", "-g", "10,10 100x100", "-"]]


def test_session_failed_grab_area_cancelled(cm, fallback_env, spawned, tools):
    tools["slurp"] = (1, "")
    choose(cm, fallback_env, "shot-area")
    assert cm.run_session(args(dry_run=False)) == 0
    assert tools["grim"] == [] and spawned == []
