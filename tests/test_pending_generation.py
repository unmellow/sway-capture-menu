"""Part 1 follow-up: stale queued start must not clear a newer pending request."""


def test_stale_queued_start_cannot_clear_new_pending(cm, monkeypatch):
    opened = []
    monkeypatch.setattr(cm, "run_session", lambda args: opened.append(args))
    monkeypatch.setattr(cm, "_start_early_grab", lambda: None)

    # request A is queued under the current generation
    old_gen = cm.request_generation()
    cm._SESSION["pending"] = True

    # A's generation ends (a session ran and closed) before A's start runs
    cm.session_begin()
    cm.session_close()
    assert cm.request_generation() != old_gen

    # a newer request B is now queued and pending
    new_gen = cm.request_generation()
    cm._SESSION["pending"] = True
    cm._SESSION["pending_generation"] = new_gen

    # the stale start for A runs late
    assert cm.start_session({"dry_run": True}, old_gen) is False
    assert opened == []
    assert cm._SESSION["pending"] is True, "stale start cleared the newer pending request"
    assert cm._SESSION["open"] is False

    # B's own queued start still runs normally
    cm.start_session({"dry_run": True}, new_gen)
    assert len(opened) == 1
    assert cm._SESSION["pending"] is False


def test_stale_queued_start_clears_its_own_pending(cm, monkeypatch):
    """If no newer request replaced it, a stale start must not leave pending stuck."""
    opened = []
    monkeypatch.setattr(cm, "run_session", lambda args: opened.append(args))
    monkeypatch.setattr(cm, "_start_early_grab", lambda: None)
    gen = cm.request_generation()
    cm._SESSION["pending"] = True
    cm._SESSION["pending_generation"] = gen
    cm.session_begin()
    cm.session_close()
    assert cm.start_session({}, gen) is False
    assert opened == []
    assert cm._SESSION["pending"] is False
