"""Priority 2: single-instance ownership of the resident helper."""
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "capture-menu.py"

# Child: import the script headlessly, wait for a start signal, try to take
# the helper lock, report OWNER or DENIED, then stay alive while stdin is open.
CHILD = textwrap.dedent("""
    import sys, importlib.util
    sys.argv = ["capture-menu.py", "--list"]
    spec = importlib.util.spec_from_file_location("capture_menu", %r)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.stdin.readline()
    fd = mod.acquire_helper_lock()
    print("OWNER" if fd is not None else "DENIED", flush=True)
    sys.stdin.read()
""") % str(SCRIPT)


def spawn():
    return subprocess.Popen([sys.executable, "-c", CHILD], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)


def go(p):
    p.stdin.write("go\n")
    p.stdin.flush()
    return p.stdout.readline().strip()


def stop(procs):
    for p in procs:
        if p.poll() is None:
            p.terminate()          # our own children only
        p.wait(timeout=10)


def test_only_one_process_owns_menu(cm):
    """While one process holds the helper lock, another process is refused;
    once the owner exits, the lock is free again (no stale lock)."""
    owner, other = spawn(), spawn()
    try:
        assert go(owner) == "OWNER"
        assert go(other) == "DENIED"
        assert cm.acquire_helper_lock() is None     # this process too
    finally:
        stop([owner, other])
    again = spawn()
    try:
        assert go(again) == "OWNER"
    finally:
        stop([again])


def test_simultaneous_launches_have_one_owner(cm):
    """Helpers released at the same moment: exactly one becomes owner."""
    for _round in range(3):
        procs = [spawn() for _ in range(8)]
        try:
            for p in procs:
                p.stdin.write("go\n")
            for p in procs:
                p.stdin.flush()
            results = [p.stdout.readline().strip() for p in procs]
            assert results.count("OWNER") == 1, results
            assert results.count("DENIED") == len(procs) - 1, results
        finally:
            stop(procs)


def wait_for(pred, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


def start_daemon():
    # Point GTK at no display so the helper cannot open a window; it still
    # takes the lock and binds its socket before entering the main loop.
    env = dict(os.environ, WAYLAND_DISPLAY="capture-menu-test-none", DISPLAY="")
    env.pop("GDK_BACKEND", None)
    return subprocess.Popen([sys.executable, str(SCRIPT), "--daemon"], env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True)


def test_daemon_processes_single_owner(cm, runtime_dir):
    """Real --daemon processes in a private runtime dir: the second exits."""
    lock = os.path.join(runtime_dir, "capture-menu.lock")
    d1 = start_daemon()
    d2 = None
    try:
        started = wait_for(lambda: os.path.exists(lock) or d1.poll() is not None)
        time.sleep(0.5)
        if not started or d1.poll() is not None or not os.path.exists(lock):
            stop([d1])
            pytest.skip("helper did not stay running headless: " + d1.stderr.read()[-300:])
        assert cm.acquire_helper_lock() is None
        d2 = start_daemon()
        assert d2.wait(timeout=10) == 0
        assert "helper already running" in d2.stderr.read()
        assert d1.poll() is None
    finally:
        stop([d for d in (d1, d2) if d is not None])


def test_lock_non_contention_oserror_propagates(cm, tmp_path, monkeypatch):
    """Only BlockingIOError means 'another helper owns it'; other errors raise."""
    import fcntl
    import errno

    def broken_flock(fd, op):
        raise OSError(errno.EIO, "simulated flock failure")
    monkeypatch.setattr(fcntl, "flock", broken_flock)
    with pytest.raises(OSError) as ei:
        cm.acquire_helper_lock(str(tmp_path / "capture-menu.lock"))
    assert not isinstance(ei.value, BlockingIOError)
    assert cm._HELPER_LOCK_FD is None

    # a path that cannot be opened is an error too, not contention
    monkeypatch.undo()
    with pytest.raises(OSError):
        cm.acquire_helper_lock(str(tmp_path / "missing-dir" / "capture-menu.lock"))


def test_failed_lock_acquisition_never_creates_socket(cm, runtime_dir, monkeypatch):
    import fcntl
    import errno
    sock = os.path.join(runtime_dir, "capture-menu.sock")
    assert not os.path.exists(sock)

    def broken_flock(fd, op):
        raise PermissionError(errno.EACCES, "simulated")
    monkeypatch.setattr(fcntl, "flock", broken_flock)
    with pytest.raises(PermissionError):
        cm.daemon_main()
    assert not os.path.exists(sock)

    # contention: returns 0 ("already running") and still creates no socket
    monkeypatch.setattr(fcntl, "flock", lambda fd, op: (_ for _ in ()).throw(BlockingIOError()))
    assert cm.daemon_main() == 0
    assert not os.path.exists(sock)


def test_lock_released_after_owner_crash(cm):
    """Owner is SIGKILLed: the kernel drops its flock, a new process gets it."""
    owner = spawn()
    try:
        assert go(owner) == "OWNER"
        blocked = spawn()
        try:
            assert go(blocked) == "DENIED"
        finally:
            stop([blocked])
        owner.kill()               # SIGKILL, our own child only
        assert owner.wait(timeout=10) == -9
    finally:
        stop([owner])
    after = spawn()
    try:
        assert go(after) == "OWNER"
    finally:
        stop([after])
