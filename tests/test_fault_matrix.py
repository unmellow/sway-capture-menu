"""Priority 6: delayed events and a fault-injection matrix over the real script."""
import json
import socket
import types

import pytest


REAL_PICK = None
REAL_MENU = None


class StopHere(BaseException):   # not swallowed by the script's except Exception
    pass


def args(**kw):
    d = dict(dry_run=True, list=False, close_after=0, daemon=False, no_daemon=True)
    d.update(kw)
    return types.SimpleNamespace(**d)


def snap(cm, name="DP-1", x=0):
    return cm.OutputSnapshot(name=name, width=1920, height=1080, scale=1.0, x=x, y=0)


class FakeFreeze:
    instances = []

    def __init__(self, pixbuf, output, fail=None):
        self.output = output
        self.lifts = 0
        self.shown = False
        FakeFreeze.instances.append(self)
        if fail == "init":
            raise RuntimeError("freeze init failed")
        self.fail = fail

    def realize(self):
        pass

    def get_window(self):
        return None

    def show_all(self):
        if self.fail == "map":
            raise RuntimeError("freeze failed to map")
        self.shown = True

    def present_now(self):
        pass

    def lift(self):
        self.lifts += 1

    area = types.SimpleNamespace(connect_after=lambda *a: 1)

    def connect(self, *a):
        return 1


class FakeLoop:
    def __init__(self, on_run=None):
        self.on_run = on_run
        self.running = False

    def run(self):
        self.running = True
        if self.on_run:
            self.on_run()
        self.running = False

    def quit(self):
        self.running = False

    def is_running(self):
        return self.running


def make_menu_cls(cm, on_run=None, chosen=None, log=None):
    class FakeMenu:
        def __init__(self, dry_run, loop):
            self.dry_run = dry_run
            self.loop = loop
            if on_run:
                loop.run = lambda: (setattr(loop, "running", True), on_run(self), setattr(loop, "running", False))
            self.chosen = None
            self.first_btn = None
            self.default_desc = ""
            self.generation = None
            self.destroyed = 0
            if log is not None:
                log.append(("menu", self))

        def destroy(self):
            self.destroyed += 1

        def refresh_recorder_state(self):
            pass

        def show_all(self):
            pass

        def present(self):
            pass

        def close_menu(self):
            self.loop.quit()

        def pick(self, eid):
            REAL_PICK(self, eid)
    return FakeMenu


@pytest.fixture
def env(cm, monkeypatch):
    """Headless session environment with fakes for GTK windows and grim."""
    FakeFreeze.instances = []
    global REAL_PICK
    REAL_PICK = cm.Menu.pick
    global REAL_MENU
    REAL_MENU = cm.Menu
    log = []
    monkeypatch.delenv("CAPTURE_MENU_NO_FREEZE", raising=False)
    monkeypatch.setattr(cm.sys, "argv", ["capture-menu.py"])
    monkeypatch.setattr(cm, "_early_toggle_closes", lambda: False)
    monkeypatch.setattr(cm, "Freeze", FakeFreeze)
    monkeypatch.setattr(cm, "watch_freeze_presented", lambda f, g: None)
    monkeypatch.setattr(cm, "wait_menu_gone", lambda w: None)
    monkeypatch.setattr(cm, "pin_output", lambda: snap(cm))
    monkeypatch.setattr(cm, "grab_output", lambda name: object())
    monkeypatch.setattr(cm.GLib, "MainLoop", FakeLoop)
    monkeypatch.setattr(cm.GLib, "timeout_add", lambda *a: 999)
    monkeypatch.setattr(cm.GLib, "source_remove", lambda sid: True)
    for name in ("GLibUnix",):
        pass
    monkeypatch.setattr(cm, "Menu", make_menu_cls(cm, log=log))
    # no real signals: pretend adding returns an id
    monkeypatch.setattr(cm.GLib, "unix_signal_add", lambda *a: 500, raising=False)
    cm._PRE.update(proc=None, path=None, output=None)
    yield types.SimpleNamespace(log=log)
    cm._PRE.update(proc=None, path=None, output=None)


def send_request(cm, payload=b"{}\n"):
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    path = cm.DAEMON_SOCK + ".fault"
    try:
        import os
        try:
            os.remove(path)
        except OSError:
            pass
        srv.bind(path)
        srv.listen(2)
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c.connect(path)
        c.sendall(payload)
        c.close()
        cm.on_request(srv, None, None)
    finally:
        srv.close()
        import os
        try:
            os.remove(path)
        except OSError:
            pass


# 1. Escape/cancel before screenshot completes -> no menu, cleanup once
def test_cancel_before_screenshot_completes(cm, env, monkeypatch):
    calls = []
    real_cleanup = cm.cleanup_session

    def counting():
        r = real_cleanup()
        calls.append(r)
        return r
    monkeypatch.setattr(cm, "cleanup_session", counting)

    def grab(name):
        cm._SESSION["cancel"] = True          # Escape/second Print during the grab
        return object()
    monkeypatch.setattr(cm, "grab_output", grab)
    assert cm.run_session(args()) == 0
    menus = [m for k, m in env.log if k == "menu"]
    assert len(menus) == 1 and menus[0].destroyed == 1   # built but never shown
    assert calls.count(True) == 1
    assert cm.session_state() == "CLOSED"


# 2. Print twice during startup -> one session
def test_print_twice_during_startup(cm, env, monkeypatch):
    scheduled = []
    monkeypatch.setattr(cm.GLib, "idle_add", lambda fn, *a: scheduled.append((fn, a)) or 1)
    send_request(cm)
    send_request(cm)
    assert len(scheduled) == 1                 # second Print while queued is ignored
    assert cm._SESSION["pending"] is True


# 3. Print during closing -> no overlapping session
def test_print_during_closing_no_overlap(cm, env, monkeypatch):
    opened = []
    monkeypatch.setattr(cm, "run_session", lambda a: opened.append(a))
    monkeypatch.setattr(cm, "_start_early_grab", lambda: None)
    gen = cm.session_begin()
    cm._SESSION["open"] = True
    cm.session_close()                         # closing
    cm._SESSION["open"] = False
    scheduled = []
    monkeypatch.setattr(cm.GLib, "idle_add", lambda fn, *a: scheduled.append((fn, a)) or 1)
    send_request(cm)                           # next Print starts exactly one new session
    assert len(scheduled) == 1
    fn, a = scheduled[0]
    fn(*a)
    assert len(opened) == 1


# 4. Old callbacks after reopen are discarded
def test_old_callbacks_after_reopen_discarded(cm, env):
    gen1 = cm.session_begin()
    cm.session_frame_ready(gen1)
    cm.session_close()
    gen2 = cm.session_begin()
    cm.session_frame_ready(gen2)
    before = dict(cm._SESSION)
    assert cm.session_presented(gen1) is False
    assert cm.session_frame_ready(gen1) is False
    assert cm.session_present_timeout(gen1) is False
    strip = lambda d: {k: v for k, v in d.items() if k != "present_timeout_id"}
    assert strip(cm._SESSION) == strip(before)
    assert not cm.session_ready(gen2)

    pills = []
    menu = types.SimpleNamespace(loop=None, generation=gen1, replay_tiles=[],
                                 pills=types.SimpleNamespace(
                                     get_children=lambda: [], remove=lambda c: pills.append(c),
                                     pack_start=lambda *a: pills.append(a), show_all=lambda: pills.append("s")),
                                 pill=lambda *a: a)
    REAL_MENU.show_recorder_state(menu, True, True, gen1)
    assert pills == []


# 5. Focus change during screenshot keeps pinned snapshot
def test_focus_change_keeps_pinned_output(cm, env, monkeypatch):
    pinned = snap(cm, "DP-1")
    monkeypatch.setattr(cm, "pin_output", lambda: pinned)
    grabbed = []
    monkeypatch.setattr(cm, "grab_output", lambda name: grabbed.append(name) or object())
    cm.run_session(args())
    assert grabbed == ["DP-1"]
    assert FakeFreeze.instances[0].output is pinned


# 6. map/show before presentation -> not READY
def test_map_before_presentation_not_ready(cm, env):
    gen = cm.session_begin()
    cm.session_frame_ready(gen)
    # freeze shown/mapped, but no paint signal yet
    assert cm.session_state() == "FRAME_READY"
    assert not cm.session_ready(gen)


def test_real_session_not_ready_when_menu_shown_before_paint(cm, env, monkeypatch):
    seen = {}

    def on_run(menu):
        seen["ready"] = cm.session_ready(menu.generation)
        seen["state"] = cm.session_state()
    monkeypatch.setattr(cm, "Menu", make_menu_cls(cm, on_run=on_run, log=env.log))
    cm.run_session(args())
    assert seen == {"ready": False, "state": "FRAME_READY"}


# 7. Presentation after timeout or close -> ignored / harmless
def test_presentation_after_timeout_or_close(cm, env):
    gen = cm.session_begin()
    cm.session_frame_ready(gen)
    cm.session_present_timeout(gen)
    assert cm.session_state() == "READY_DEGRADED"
    cm.session_presented(gen)                  # late paint: confirms, still usable
    assert cm.session_ready(gen)
    cm.session_close()
    assert cm.session_presented(gen) is False
    assert cm.session_state() == "CLOSED"


# 8. close called twice -> cleanup once
def test_close_twice_cleanup_once(cm, env):
    cm.cleanup_reset()
    fr = FakeFreeze(None, None)
    cm._CLEANUP["freeze"] = fr
    assert cm.cleanup_session() is True
    assert cm.cleanup_session() is False
    assert fr.lifts == 1


def test_subprocess_finished_cleanup_once(cm, env):
    class P:
        terminated = 0
        def poll(self): return 0
        def terminate(self): P.terminated += 1
    cm.cleanup_reset()
    cm._CLEANUP["procs"].append(P())
    cm.cleanup_session()
    cm.cleanup_session()
    assert P.terminated == 0


# 9. Freeze fails to map / raises -> handled, cleaned up
@pytest.mark.parametrize("fail", ["init", "map"])
def test_freeze_failure_handled(cm, env, monkeypatch, fail):
    monkeypatch.setattr(cm, "Freeze", lambda pb, out: FakeFreeze(pb, out, fail=fail))
    seen = {}

    def on_run(menu):
        seen["state"] = cm.session_state()
    monkeypatch.setattr(cm, "Menu", make_menu_cls(cm, on_run=on_run, log=env.log))
    assert cm.run_session(args()) == 0
    assert seen["state"] == "READY"            # no freeze: usable right away
    if fail == "map":
        # the freeze existed: it is lifted exactly once
        assert [f.lifts for f in FakeFreeze.instances] == [1]
    else:
        # constructor raised: no Freeze object was ever handed to the session
        assert all(f.lifts == 0 for f in FakeFreeze.instances)
    assert cm._CLEANUP["freeze"] is None
    assert cm.session_state() == "CLOSED"


# 10. grim fails -> no invalid frame displayed
@pytest.mark.parametrize("data,rc", [(b"", 1), (b"", 0), (b"not a ppm", 0)])
def test_grim_failure_no_invalid_frame(cm, env, monkeypatch, data, rc):
    class Proc:
        returncode = rc
        def communicate(self, timeout=None): return data, b""
        def kill(self): pass
        def poll(self): return rc
    cm._PRE.update(proc=Proc(), path=None, output=snap(cm))
    monkeypatch.setattr(cm, "pin_output", lambda: snap(cm))
    monkeypatch.setattr(cm, "grab_output", lambda name: None)   # retry fails too
    monkeypatch.setenv("CAPTURE_MENU_NO_FREEZE", "")
    monkeypatch.delenv("CAPTURE_MENU_NO_FREEZE")
    cm.run_session(args())
    assert FakeFreeze.instances == []


def test_ppm_pixbuf_rejects_bad_data(cm):
    assert cm.ppm_pixbuf(b"") is None
    assert cm.ppm_pixbuf(b"P6\n4 4\n255\nshort") is None


# 11. Recording starts -> freeze released before the recording runs
def test_recording_releases_freeze_first(cm, env, monkeypatch):
    order = []
    monkeypatch.setattr(cm, "freeze_lift", lambda f: order.append("lift") if f is not None else None)

    def on_run(menu):
        menu.generation = menu.generation
        cm.session_presented(menu.generation)
        menu.chosen = "rec-screen"
    monkeypatch.setattr(cm, "Menu", make_menu_cls(cm, on_run=on_run, log=env.log))
    monkeypatch.setattr(cm, "run_entry", lambda eid, dry: order.append(("run", eid)))
    cm.run_session(args())
    assert order == ["lift", ("run", "rec-screen")]


# 12. Click/activate while closing -> no capture action
def test_activation_while_closing_ignored(cm, env):
    gen = cm.session_begin()
    cm.session_frame_ready(gen)
    cm.session_presented(gen)
    assert cm.session_ready(gen)
    menu = types.SimpleNamespace(generation=gen, chosen=None, close_menu=lambda: None)
    cm.session_close()
    REAL_PICK(menu, "shot-screen")
    assert menu.chosen is None


CASES = [
    "cancel_before_screenshot_completes",
    "print_twice_during_startup",
    "print_during_closing_no_overlap",
    "old_callbacks_after_reopen_discarded",
    "focus_change_keeps_pinned_output",
    "map_before_presentation_not_ready",
    "presentation_after_timeout_or_close",
    "close_twice_cleanup_once",
    "freeze_failure_handled",
    "grim_failure_no_invalid_frame",
    "recording_releases_freeze_first",
    "activation_while_closing_ignored",
]


@pytest.mark.parametrize("case", CASES)
def test_fault_matrix(case):
    assert "test_" + case in globals()
