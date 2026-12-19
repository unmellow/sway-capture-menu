"""Priority 4: freeze readiness ordering (FRAME_READY / PRESENTED -> READY)."""
import types


class FakeScheduler:
    """Deterministic event queue: events run only when the test says so."""

    def __init__(self):
        self.queue = []

    def schedule(self, fn, *args):
        self.queue.append((fn, args))

    def run_next(self):
        fn, args = self.queue.pop(0)
        return fn(*args)

    def run_all(self):
        while self.queue:
            self.run_next()


def fake_menu(gen):
    closed = []
    m = types.SimpleNamespace(generation=gen, chosen=None,
                              close_menu=lambda: closed.append(True))
    return m, closed


def pick(cm, menu, eid="shot-screen"):
    cm.Menu.pick(menu, eid)
    return menu.chosen


def test_menu_not_ready_before_presentation(cm):
    sched = FakeScheduler()
    gen = cm.session_begin()
    menu, _ = fake_menu(gen)
    assert cm.session_state() == "STARTING"
    assert not cm.session_ready(gen)
    assert pick(cm, menu) is None

    sched.schedule(cm.session_frame_ready, gen)
    sched.schedule(cm.session_presented, gen)

    sched.run_next()                                   # FRAME_READY
    assert cm.session_state() == "FRAME_READY"
    assert not cm.session_ready(gen)
    assert pick(cm, menu) is None                      # still ignored

    sched.run_next()                                   # PRESENTED
    assert cm.session_state() == "READY"
    assert cm.session_ready(gen)
    assert pick(cm, menu) == "shot-screen"


def test_presented_before_frame_ready_needs_both(cm):
    gen = cm.session_begin()
    cm.session_presented(gen)
    assert not cm.session_ready(gen)
    cm.session_frame_ready(gen)
    assert cm.session_ready(gen)


def test_close_keys_work_before_ready(cm):
    """Escape / Print reach close_menu regardless of readiness."""
    gen = cm.session_begin()
    calls = []
    menu = types.SimpleNamespace(generation=gen, chosen=None,
                                 close_menu=lambda: calls.append("close"))
    ev = types.SimpleNamespace(keyval=cm.Gdk.keyval_from_name("Escape"), state=0)
    assert cm.Menu.on_key(menu, None, ev) is True
    assert calls == ["close"]
    assert not cm.session_ready(gen)


def test_delayed_compositor_does_not_enable_menu(cm):
    sched = FakeScheduler()
    gen1 = cm.session_begin()
    cm.session_frame_ready(gen1)
    sched.schedule(cm.session_presented, gen1)         # presentation is late

    cm.session_close()                                 # closed before it fired
    assert cm.session_state() == "CLOSED"
    sched.run_all()                                    # late PRESENTED arrives
    assert not cm.session_ready(gen1)
    assert cm.session_state() == "CLOSED"

    # a newer session is not made READY by the old session's late callback
    gen2 = cm.session_begin()
    menu2, _ = fake_menu(gen2)
    cm.session_presented(gen1)
    cm.session_frame_ready(gen1)
    assert not cm.session_ready(gen2)
    assert pick(cm, menu2) is None
    assert cm.session_state() == "STARTING"


def test_no_freeze_mode_becomes_ready(cm):
    gen = cm.session_begin()
    menu, _ = fake_menu(gen)
    assert not cm.session_ready(gen)
    assert cm.session_no_freeze_ready(gen)
    assert cm.session_state() == "READY"
    assert pick(cm, menu) == "shot-screen"


def test_run_session_without_freeze_is_ready(cm, monkeypatch):
    """Real run_session with CAPTURE_MENU_NO_FREEZE reaches READY before the menu loop."""
    monkeypatch.setenv("CAPTURE_MENU_NO_FREEZE", "1")
    seen = {}

    class StopHere(BaseException):
        pass

    def fake_menu_cls(dry_run, loop):
        seen["state"] = cm.session_state()
        seen["ready"] = cm.session_ready(cm._SESSION["generation"])
        raise StopHere()
    monkeypatch.setattr(cm, "Menu", fake_menu_cls)
    monkeypatch.setattr(cm, "freeze_lift", lambda f: None)
    args = types.SimpleNamespace(dry_run=True, list=False, close_after=0,
                                 daemon=False, no_daemon=True)
    try:
        cm.run_session(args)
    except StopHere:
        pass
    assert seen == {"state": "READY", "ready": True}



# --- fallback timeout ------------------------------------------------------

class FakeTimers:
    """Records GLib.timeout_add / source_remove instead of running timers."""

    def __init__(self):
        self.added = []
        self.removed = []
        self._next = 100

    def timeout_add(self, ms, fn, *args):
        self._next += 1
        self.added.append((self._next, ms, fn, args))
        return self._next

    def source_remove(self, tid):
        self.removed.append(tid)
        return True


import pytest


@pytest.fixture
def timers(cm, monkeypatch):
    ft = FakeTimers()
    monkeypatch.setattr(cm.GLib, "timeout_add", ft.timeout_add)
    monkeypatch.setattr(cm.GLib, "source_remove", ft.source_remove)
    cm._SESSION["present_timeout_id"] = None
    return ft


def test_missing_after_paint_timeout_makes_degraded_ready(cm, timers):
    gen = cm.session_begin()
    menu, _ = fake_menu(gen)
    cm.session_frame_ready(gen)
    cm.arm_present_timeout(gen)
    assert len(timers.added) == 1
    tid, ms, fn, args = timers.added[0]
    assert 250 <= ms <= 300 and fn is cm.session_present_timeout and args == (gen,)
    assert not cm.session_ready(gen)

    fn(*args)                                          # timeout fires, no paint
    assert cm.session_state() == "READY_DEGRADED"
    assert cm.session_ready(gen)
    assert cm._SESSION["presented"] is False
    assert cm._SESSION["presentation_confirmed"] is False
    assert cm._SESSION["degraded_ready"] is True
    assert pick(cm, menu) == "shot-screen"


def test_after_paint_before_timeout_is_normal_ready(cm, timers):
    gen = cm.session_begin()
    cm.session_frame_ready(gen)
    cm.arm_present_timeout(gen)
    tid = timers.added[0][0]
    cm.session_presented(gen)                          # paint arrives in time
    assert tid in timers.removed                       # timeout cancelled
    assert cm.session_state() == "READY"
    assert cm._SESSION["presentation_confirmed"] is True
    cm.session_present_timeout(gen)                    # if it still fired: harmless
    assert cm.session_state() == "READY"
    assert cm._SESSION["degraded_ready"] is False


def test_late_after_paint_after_degraded_confirms(cm, timers):
    gen = cm.session_begin()
    cm.session_frame_ready(gen)
    cm.session_present_timeout(gen)
    assert cm.session_state() == "READY_DEGRADED"
    cm.session_presented(gen)
    assert cm.session_state() == "READY"
    assert cm._SESSION["presentation_confirmed"] is True


def test_timeout_after_close_cannot_unlock(cm, timers):
    gen1 = cm.session_begin()
    cm.session_frame_ready(gen1)
    cm.arm_present_timeout(gen1)
    tid = timers.added[0][0]
    cm.session_close()
    assert tid in timers.removed
    cm.session_present_timeout(gen1)
    assert cm.session_state() == "CLOSED"
    assert not cm.session_ready(gen1)

    gen2 = cm.session_begin()
    cm.session_frame_ready(gen2)
    cm.session_present_timeout(gen1)                   # old session's timeout
    assert cm.session_state() == "FRAME_READY"
    assert not cm.session_ready(gen2)


def test_stale_timeout_does_not_untrack_newer_session_timer(cm, timers):
    gen_a = cm.session_begin()
    cm.arm_present_timeout(gen_a)
    tid_a = cm._SESSION["present_timeout_id"]
    cm.session_close()
    assert tid_a in timers.removed

    gen_b = cm.session_begin()
    cm.arm_present_timeout(gen_b)
    tid_b = cm._SESSION["present_timeout_id"]
    assert tid_b != tid_a

    assert cm.session_present_timeout(gen_a) is False   # A's delayed callback
    assert cm._SESSION["present_timeout_id"] == tid_b   # B's timer still tracked
    assert cm.session_state() == "STARTING"

    cm.session_close()                                  # B closes: its timer is cancelled
    assert tid_b in timers.removed
    assert cm._SESSION["present_timeout_id"] is None


def test_stale_timeout_then_newer_session_presents(cm, timers):
    gen_a = cm.session_begin()
    cm.arm_present_timeout(gen_a)
    cm.session_close()
    gen_b = cm.session_begin()
    cm.arm_present_timeout(gen_b)
    tid_b = cm._SESSION["present_timeout_id"]
    cm.session_present_timeout(gen_a)
    assert cm._SESSION["present_timeout_id"] == tid_b
    cm.session_presented(gen_b)
    assert tid_b in timers.removed
    assert cm._SESSION["present_timeout_id"] is None


def test_late_paint_after_degraded_clears_degraded_flag(cm, timers):
    gen = cm.session_begin()
    cm.session_frame_ready(gen)
    cm.session_present_timeout(gen)
    assert cm._SESSION["degraded_ready"] is True
    cm.session_presented(gen)
    assert cm.session_state() == "READY"
    assert cm._SESSION["degraded_ready"] is False
