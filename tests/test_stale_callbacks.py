"""Priority 1: stale callback invalidation (session generation)."""
import types


class FakeLoop:
    def __init__(self, running=True):
        self.running = running

    def is_running(self):
        return self.running


class FakePills:
    """Stands in for the menu's status pill box; records every change."""

    def __init__(self):
        self.changes = []

    def get_children(self):
        return []

    def remove(self, c):
        self.changes.append(("remove", c))

    def pack_start(self, child, *a):
        self.changes.append(("pack", child))

    def show_all(self):
        self.changes.append(("show",))


def fake_menu(generation, running=True):
    return types.SimpleNamespace(loop=FakeLoop(running), pills=FakePills(),
                                 generation=generation, replay_tiles=[],
                                 pill=lambda text, kind: (text, kind))


def test_stale_frame_callback_cannot_open_menu(cm, monkeypatch):
    """A queued start whose session was ended before it ran must not open a menu."""
    opened = []
    monkeypatch.setattr(cm, "run_session", lambda args: opened.append(args))
    monkeypatch.setattr(cm, "_start_early_grab", lambda: None)

    scheduled = []
    monkeypatch.setattr(cm.GLib, "idle_add", lambda fn, *a: scheduled.append((fn, a)) or 1)

    import socket
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    path = cm.DAEMON_SOCK + ".test-stale"
    try:
        srv.bind(path)
        srv.listen(2)
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c.connect(path)
        c.sendall(b'{"dry_run": true}\n')
        c.close()
        cm.on_request(srv, None, None)
    finally:
        srv.close()
        try:
            import os
            os.remove(path)
        except OSError:
            pass

    assert len(scheduled) == 1
    fn, args = scheduled[0]
    assert fn is cm.start_session
    # the session this request belongs to is ended before the queued start runs
    cm.session_begin()
    cm.session_close()

    fn(*args)
    assert opened == []
    assert cm._SESSION["open"] is False
    assert not cm._SESSION.get("pending")


def test_queued_start_still_opens_when_current(cm, monkeypatch):
    """Control: the same queued start opens the menu when nothing ended it."""
    opened = []
    monkeypatch.setattr(cm, "run_session", lambda args: opened.append(args))
    monkeypatch.setattr(cm, "_start_early_grab", lambda: None)
    gen = cm.request_generation()
    cm._SESSION["pending"] = True
    cm.start_session({"dry_run": True}, gen)
    assert len(opened) == 1 and opened[0].dry_run is True
    assert cm._SESSION["open"] is False


def test_old_callback_cannot_mutate_new_session(cm):
    """Recorder status from session 1 arriving during session 2 changes nothing."""
    gen1 = cm.session_begin()
    old = fake_menu(gen1)
    cm.session_close()

    gen2 = cm.session_begin()
    assert gen2 != gen1
    new = fake_menu(gen2)
    before = dict(cm._SESSION)

    assert cm.Menu.show_recorder_state(old, True, True, gen1) is False
    assert old.pills.changes == []
    assert new.pills.changes == []
    assert cm._SESSION == before
    assert cm.session_valid(gen2)

    # the current session's own callback still updates its pills
    assert cm.Menu.show_recorder_state(new, True, False, gen2) is False
    assert new.pills.changes


def test_closed_session_callback_is_ignored(cm):
    gen = cm.session_begin()
    m = fake_menu(gen)
    cm.session_close()
    cm.Menu.show_recorder_state(m, False, False, gen)
    assert m.pills.changes == []
    assert not cm.session_valid(gen)


def test_close_is_idempotent_for_generation(cm):
    g = cm.session_begin()
    cm.session_close()
    after = cm.request_generation()
    cm.session_close()
    assert cm.request_generation() == after
    assert after == g + 1
