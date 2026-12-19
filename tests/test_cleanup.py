"""Priority 5: idempotent cleanup."""
import os
import types

import pytest


class StopHere(BaseException):
    pass


class FakeFreeze:
    def __init__(self):
        self.lifts = 0

    def lift(self):
        self.lifts += 1


class FakeWin:
    def __init__(self):
        self.destroyed = 0

    def destroy(self):
        self.destroyed += 1


class FakeProc:
    def __init__(self, alive=True):
        self.alive = alive
        self.terminated = 0
        self.killed = 0

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        self.terminated += 1
        self.alive = False

    def kill(self):
        self.killed += 1
        self.alive = False

    def wait(self, timeout=None):
        return 0


class FakeClock:
    def __init__(self):
        self.disconnected = 0

    def disconnect(self, hid):
        self.disconnected += 1


@pytest.fixture
def sources(cm, monkeypatch):
    removed = []
    monkeypatch.setattr(cm.GLib, "source_remove", lambda sid: removed.append(sid) or True)
    return removed


@pytest.fixture
def resources(cm, sources, tmp_path):
    cm.cleanup_reset()
    cm.session_begin()
    fr, win, proc, clock = FakeFreeze(), FakeWin(), FakeProc(), FakeClock()
    tmp = tmp_path / "pre-frame.ppm"
    tmp.write_bytes(b"x")
    cm._CLEANUP["freeze"] = fr
    cm._CLEANUP["win"] = win
    cm._CLEANUP["procs"].append(proc)
    cm._CLEANUP["paths"].append(str(tmp))
    for sid in (11, 12, 13):
        cm.cleanup_add_source(sid)
    cm.cleanup_add_handler(clock, 7)
    return types.SimpleNamespace(freeze=fr, win=win, proc=proc, clock=clock, tmp=tmp,
                                 removed=sources)


def assert_released_once(r):
    assert r.freeze.lifts == 1
    assert r.win.destroyed == 1
    assert r.proc.terminated <= 1 and r.proc.terminated == 1
    assert sorted(r.removed) == [11, 12, 13]
    assert r.clock.disconnected == 1
    assert not r.tmp.exists()


def test_cleanup_is_idempotent(cm, resources):
    assert cm.cleanup_session() is True
    assert_released_once(resources)
    for _ in range(3):
        assert cm.cleanup_session() is False
    assert_released_once(resources)
    assert cm.session_state() == "CLOSED"


def test_repeated_close_calls(cm, resources):
    cm.session_close()
    gen_after = cm.request_generation()
    cm.session_close()
    assert cm.request_generation() == gen_after
    cm.cleanup_session()
    cm.session_close()
    cm.cleanup_session()
    assert_released_once(resources)


def _args():
    return types.SimpleNamespace(dry_run=True, list=False, close_after=0,
                                 daemon=False, no_daemon=True)


def test_cleanup_on_cancel(cm, monkeypatch, sources):
    """Second Print before the menu is up: session ends, cleanup runs once."""
    monkeypatch.setenv("CAPTURE_MENU_NO_FREEZE", "1")
    lifts = []
    monkeypatch.setattr(cm, "freeze_lift", lambda f: lifts.append(f))
    destroyed = []

    class FakeMenu:
        def __init__(self, dry_run, loop):
            self.generation = None
            cm._SESSION["cancel"] = True       # second Print arrived during startup
        def destroy(self):
            destroyed.append(1)
    monkeypatch.setattr(cm, "Menu", FakeMenu)
    assert cm.run_session(_args()) == 0
    assert destroyed == [1]
    assert cm.session_state() == "CLOSED"
    assert cm._SESSION["win"] is None
    assert cm.cleanup_session() is False       # already cleaned
    assert destroyed == [1]


def test_cleanup_on_exception(cm, monkeypatch, sources):
    monkeypatch.setenv("CAPTURE_MENU_NO_FREEZE", "1")

    class BoomMenu:
        def __init__(self, dry_run, loop):
            raise RuntimeError("menu boom")
    monkeypatch.setattr(cm, "Menu", BoomMenu)
    with pytest.raises(RuntimeError):
        cm.run_session(_args())
    assert cm.session_state() == "CLOSED"
    assert cm._CLEANUP["done"] is True
    assert not os.path.exists(cm.PIDFILE)
    assert cm.cleanup_session() is False


def test_cleanup_on_grab_exception(cm, monkeypatch, sources):
    """Failure while grabbing (before the menu) still cleans up once."""
    monkeypatch.delenv("CAPTURE_MENU_NO_FREEZE", raising=False)
    cm._PRE.update(proc=None, path=None, output=None)
    monkeypatch.setattr(cm, "pin_output", lambda: cm.OutputSnapshot("DP-1", 1920, 1080, 1.0))

    def boom(name):
        raise RuntimeError("grab boom")
    monkeypatch.setattr(cm, "grab_output", boom)
    with pytest.raises(RuntimeError):
        cm.run_session(_args())
    assert cm.session_state() == "CLOSED"
    assert cm._CLEANUP["done"] is True
    assert not os.path.exists(cm.PIDFILE)


def test_finished_grim_child_not_terminated(cm, sources):
    cm.cleanup_reset()
    proc = FakeProc(alive=False)
    cm._CLEANUP["procs"].append(proc)
    cm.cleanup_session()
    cm.cleanup_session()
    assert proc.terminated == 0 and proc.killed == 0
