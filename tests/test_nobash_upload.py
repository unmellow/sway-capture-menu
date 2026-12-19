"""Bash removal: direct swappy launch and the curl upload paths (sync + Gio async)."""
import os
import types

import pytest

URL = "https://x0.at/abc123.png"


class FakeProc:
    def __init__(self, rc=0, out=URL + "\n", err="", exited=True):
        self.rc, self.out, self.err, self.exited = rc, out, err, exited

    def communicate_utf8_finish(self, res):
        if isinstance(self.out, Exception):
            raise self.out
        return True, self.out, self.err

    def get_if_exited(self):
        return self.exited

    def get_exit_status(self):
        return self.rc


@pytest.fixture
def env(cm, monkeypatch, tmp_path):
    e = types.SimpleNamespace(spawned=[], runs=[], launchers=[], notes=[], level=0,
                              curl=(0, URL + "\n", ""), spawn_error=None, proc=FakeProc())

    def fake_popen(argv, stdin=None, stdout=None, stderr=None, **kw):
        e.spawned.append(list(argv))
        if list(argv)[0] == "notify-send":
            e.notes.append(list(argv)[3:])
        return types.SimpleNamespace(pid=1)
    monkeypatch.setattr(cm.subprocess, "Popen", fake_popen)

    def fake_run(argv, stdin=None, **kw):
        e.runs.append((list(argv), stdin.read()))
        rc, out, err = e.curl
        return types.SimpleNamespace(returncode=rc, stdout=out, stderr=err)
    monkeypatch.setattr(cm.subprocess, "run", fake_run)
    monkeypatch.setattr(cm.Gtk, "main_level", lambda: e.level)

    class Launcher:
        def __init__(self, flags):
            self.flags = flags
            self.data = None

        def take_stdin_fd(self, fd):
            self.data = os.read(os.dup(fd), 1000)

        def spawnv(self, argv):
            if e.spawn_error:
                raise e.spawn_error
            e.launchers.append((list(argv), self.data))
            proc = e.proc

            def communicate(stdin, cancellable, cb):
                cb(proc, None)
            proc.communicate_utf8_async = communicate
            return proc
    monkeypatch.setattr(cm.Gio.SubprocessLauncher, "new", staticmethod(Launcher))
    return e


def image(tmp_path):
    p = tmp_path / "shot.png"
    p.write_bytes(b"PNG")
    return str(p)


def wl_copy_calls(e):
    return [a for a in e.spawned if a[0] == "wl-copy"]


# --- sync upload (direct launch, no main loop) -------------------------------

def test_sync_upload_success_copies_url_and_notifies(cm, env, tmp_path):
    img = image(tmp_path)
    cm.run_frozen_shot("up-screen", img, False)
    assert env.runs == [(cm.UPLOAD_CMD, b"PNG")]
    assert cm.UPLOAD_CMD[:2] == ["curl", "-fsS"]
    assert wl_copy_calls(env) == [["wl-copy", "--", URL]]
    assert ["Screenshot uploaded", URL] in env.notes
    assert not os.path.exists(img)


@pytest.mark.parametrize("curl", [
    (22, "", "curl: (22) The requested URL returned error: 500"),   # non-zero exit
    (0, "", ""),                                                    # empty output
    (0, "   \n", ""),                                               # blank output
    (0, "not a url\n", ""),                                         # non-URL output
    (0, "https://x0.at/a.png extra\n", ""),                         # not a single URL
])
def test_sync_upload_failure_keeps_clipboard(cm, env, tmp_path, curl):
    env.curl = curl
    img = image(tmp_path)
    cm.run_frozen_shot("up-area", img, False)
    assert wl_copy_calls(env) == []
    assert len(env.notes) == 1 and env.notes[0][0] == "Screenshot upload failed"
    assert not os.path.exists(img)


def test_sync_upload_spawn_error_is_failure(cm, env, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("curl")
    monkeypatch.setattr(cm.subprocess, "run", boom)
    img = image(tmp_path)
    cm.run_frozen_shot("up-screen", img, False)
    assert wl_copy_calls(env) == []
    assert env.notes == [["Screenshot upload failed", "curl"]]
    assert not os.path.exists(img)


def test_upload_missing_image_notifies_failure(cm, env, tmp_path):
    cm.run_frozen_shot("up-screen", str(tmp_path / "missing.png"), False)
    assert env.runs == [] and wl_copy_calls(env) == []
    assert env.notes[0][0] == "Screenshot upload failed"


# --- async upload (helper daemon, GLib main loop running) --------------------

def test_async_upload_success_in_daemon(cm, env, tmp_path):
    env.level = 1
    img = image(tmp_path)
    cm.run_frozen_shot("up-screen", img, False)
    assert env.launchers == [(cm.UPLOAD_CMD, b"PNG")]
    assert env.runs == []                                  # no synchronous curl
    assert wl_copy_calls(env) == [["wl-copy", "--", URL]]
    assert ["Screenshot uploaded", URL] in env.notes
    assert not os.path.exists(img)


@pytest.mark.parametrize("proc", [
    FakeProc(rc=22, out="", err="curl: (22) error"),
    FakeProc(rc=0, out=""),
    FakeProc(rc=0, out="garbage"),
    FakeProc(rc=0, out=URL, exited=False),
    FakeProc(out=RuntimeError("communicate failed")),
])
def test_async_upload_failure_in_daemon(cm, env, tmp_path, proc):
    env.level = 1
    env.proc = proc
    img = image(tmp_path)
    cm.run_frozen_shot("up-screen", img, False)
    assert wl_copy_calls(env) == []
    assert len(env.notes) == 1 and env.notes[0][0] == "Screenshot upload failed"
    assert not os.path.exists(img)


def test_async_upload_spawn_failure_in_daemon(cm, env, tmp_path):
    env.level = 1
    env.spawn_error = RuntimeError("spawn failed")
    img = image(tmp_path)
    cm.run_frozen_shot("up-screen", img, False)
    assert wl_copy_calls(env) == []
    assert env.notes == [["Screenshot upload failed", "spawn failed"]]
    assert not os.path.exists(img)


def test_dry_run_frozen_upload_removes_image(cm, env, tmp_path, capsys):
    img = image(tmp_path)
    cm.run_frozen_shot("up-screen", img, True)
    assert "(frozen)" in capsys.readouterr().out
    assert env.runs == [] and env.spawned == []
    assert not os.path.exists(img)
