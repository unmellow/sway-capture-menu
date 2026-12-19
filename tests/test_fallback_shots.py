"""Dependency trim: no-freeze / failed-grab screenshot fallbacks use grim + slurp."""
import subprocess

import pytest

from test_fault_matrix import FakeFreeze, FakeLoop, args, make_menu_cls, snap

SHOTS = ["shot-screen", "shot-area", "up-screen", "up-area"]
AREA_GUARD = 'geom=$(slurp -d) && [ -n "$geom" ] && grim -g "$geom" -'


def sink(cm, eid):
    return cm.UPLOAD if eid.startswith("up-") else cm.SWAPPY


@pytest.fixture
def no_sway(cm, monkeypatch):
    """focused_output() finds nothing unless a test says otherwise."""
    monkeypatch.setattr(cm, "focused_output", lambda: None)


@pytest.fixture
def shells(cm, monkeypatch):
    calls = []
    monkeypatch.setattr(cm, "run_shell", calls.append)
    return calls


# --- run_entry() / standalone commands -------------------------------------

@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_run_entry_whole_output_with_pinned_snapshot(cm, no_sway, shells, eid):
    cm.run_entry(eid, False, snap(cm, "HDMI-A-1"))
    assert shells == [f"grim -o HDMI-A-1 - | {sink(cm, eid)}"]


@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_run_entry_whole_output_resolves_focused_output(cm, monkeypatch, shells, eid):
    monkeypatch.setattr(cm, "focused_output", lambda: snap(cm, "DP-2"))
    cm.run_entry(eid, False)
    assert shells == [f"grim -o DP-2 - | {sink(cm, eid)}"]


@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_run_entry_whole_output_without_output(cm, no_sway, shells, eid):
    cm.run_entry(eid, False)
    assert shells == [f"grim - | {sink(cm, eid)}"]


def test_output_name_is_shell_quoted(cm, no_sway, shells):
    cm.run_entry("shot-screen", False, snap(cm, "odd name"))
    assert shells == ["grim -o 'odd name' - | " + cm.SWAPPY]


@pytest.mark.parametrize("eid", ["shot-area", "up-area"])
def test_run_entry_area_uses_slurp_guard(cm, no_sway, shells, eid):
    cm.run_entry(eid, False, snap(cm))
    assert shells == [f"{AREA_GUARD} | {sink(cm, eid)}"]


@pytest.mark.parametrize("eid", SHOTS)
def test_run_entry_dry_run_prints_and_runs_nothing(cm, no_sway, shells, capsys, eid):
    cm.run_entry(eid, True)
    out = capsys.readouterr().out
    assert out.startswith(f"[dry-run] {eid}: ") and sink(cm, eid) in out
    assert ("slurp -d" in out) == (eid.endswith("area"))
    assert shells == []


@pytest.mark.parametrize("eid", SHOTS)
def test_run_entry_non_dry_run_launches_command(cm, no_sway, shells, eid):
    cm.run_entry(eid, False)
    assert shells == [cm.entry_command(eid)]


def test_non_screenshot_entries_unchanged(cm, shells):
    cm.run_entry("replay-save", False, snap(cm))
    assert shells == ["gsr-ui-cli replay-save"]


@pytest.mark.parametrize("slurp_rc,slurp_out,expect_grim", [
    (0, "10,10 100x100\n", True),     # selection made
    (1, "", False),                  # cancelled (Esc)
    (0, "", False),                  # empty selection
    (1, "10,10 100x100\n", False),   # non-zero exit
])
def test_area_cancel_guard_in_real_bash(cm, tmp_path, slurp_rc, slurp_out, expect_grim):
    """Run the area command with fake slurp/grim/swappy on PATH."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "log"
    (bindir / "slurp").write_text(f"#!/bin/sh\nprintf '%s' '{slurp_out}'\nexit {slurp_rc}\n")
    for name in ("grim", "swappy"):
        (bindir / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\ncat > /dev/null\n')
    for f in bindir.iterdir():
        f.chmod(0o755)
    cmd = cm.entry_command("shot-area")
    subprocess.run(["bash", "-c", cmd], env={"PATH": f"{bindir}:/usr/bin:/bin"},
                   input=b"", timeout=10)
    ran = log.read_text().splitlines() if log.exists() else []
    assert any(l.startswith("grim -g 10,10 100x100 -") for l in ran) is expect_grim
    assert any(l.startswith("swappy") for l in ran) is expect_grim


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
def test_session_failed_grab_whole_output_uses_pinned_output(cm, fallback_env, shells, eid):
    choose(cm, fallback_env, eid)
    assert cm.run_session(args(dry_run=False)) == 0
    assert shells == [f"grim -o DP-1 - | {sink(cm, eid)}"]


@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_session_no_freeze_whole_output_uses_pinned_output(cm, fallback_env, shells, eid):
    fallback_env.setenv("CAPTURE_MENU_NO_FREEZE", "1")
    choose(cm, fallback_env, eid)
    assert cm.run_session(args(dry_run=False)) == 0
    assert shells == [f"grim -o DP-1 - | {sink(cm, eid)}"]


@pytest.mark.parametrize("eid", ["shot-screen", "up-screen"])
def test_session_whole_output_without_any_output(cm, fallback_env, shells, eid):
    fallback_env.setattr(cm, "pin_output", lambda: None)
    choose(cm, fallback_env, eid)
    assert cm.run_session(args(dry_run=False)) == 0
    assert shells == [f"grim - | {sink(cm, eid)}"]


@pytest.mark.parametrize("eid", ["shot-area", "up-area"])
def test_session_failed_grab_area_uses_slurp_guard(cm, fallback_env, shells, eid):
    choose(cm, fallback_env, eid)
    assert cm.run_session(args(dry_run=False)) == 0
    assert shells == [f"{AREA_GUARD} | {sink(cm, eid)}"]


def test_no_grimshot_anywhere(cm):
    import pathlib
    root = pathlib.Path(cm.__file__).resolve().parent
    for name in ("capture-menu.py", "PKGBUILD"):
        assert "grimshot" not in (root / name).read_text()
