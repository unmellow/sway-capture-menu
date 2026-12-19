#!/usr/bin/env python3
"""Capture menu overlay for Sway (Print key).

GTK3 + gtk-layer-shell overlay: icon tiles, click or press the key shown on a
tile, hover for a description. Escape / click outside closes.
Commands mirror ~/.config/sway/definitions.d/20-apps-and-scripts.conf
($screenshot_*) and gsr-ui-cli. Written 2026-11-09.

  capture-menu.py                 open the menu (second call closes it)
  capture-menu.py --dry-run       open; picking an entry only prints its command
  capture-menu.py --list          print every entry and its command
  capture-menu.py --close-after N auto-close after N seconds (testing)
  capture-menu.py --daemon        stay running; later calls hand the menu to it
                                  (faster freeze). If none runs, a plain call
                                  shows the menu itself and starts one after.
                                  CAPTURE_MENU_NO_HELPER=1: never start one.

Fast path (2026-12-15c): the frame is piped from grim and kept in memory
(no temp file, no image loader); a PNG is written only when a shot is taken.
Recorder status reads /proc/*/comm instead of pgrep -a/-f, which stalled
for seconds on swapped-out processes.

Freeze (2026-12-15): before the menu is drawn, the focused output is grabbed
with grim and shown frozen fullscreen (layer OVERLAY, below the menu), like
GSR's region screenshot. The screenshot entries (o, p, Shift+O, Shift+P) are
made from that frozen frame: whole screen uses it directly, area runs slurp
over the frozen picture and crops it. Recording / replay entries lift the
freeze first and run as before. The freeze always lifts on Esc, Print,
click outside, cancel, error, SIGTERM/SIGINT/SIGHUP or a crash of this
process (the compositor removes its surfaces when it exits).
CAPTURE_MENU_NO_FREEZE=1 disables the freeze (old behaviour).
"""
import os, sys, signal, subprocess, argparse, json, tempfile, time, threading
from dataclasses import dataclass

# Fast freeze (2026-12-15b): start the screen grab BEFORE the GTK imports, so
# grim runs while Python loads GTK. The grab is uncompressed PPM (grim -t ppm),
# which skips PNG encoding; it is turned into a PNG only later, if a shot is
# actually taken. If the early grab is not possible, main() grabs as before.
_PRE = {"proc": None, "output": None}

# Runtime directory and the files in it, resolved once.
RUNTIME = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
PIDFILE = os.path.join(RUNTIME, "capture-menu.pid")
DAEMON_SOCK = os.path.join(RUNTIME, "capture-menu.sock")
HELPER_LOCK = os.path.join(RUNTIME, "capture-menu.lock")


def _running_menu_pid():
    """PID of another live capture menu recorded in the pid file, or None."""
    try:
        with open(PIDFILE) as f:
            old = int(f.read().strip())
        if old == os.getpid():
            return None
        with open(f"/proc/{old}/cmdline", "rb") as f:
            args = f.read().decode(errors="replace").split("\0")
    except (OSError, ValueError):
        return None
    if any(os.path.basename(a) in ("capture-menu", "capture-menu.py") for a in args if a):
        return old
    return None


# Output identity (2026-12-18): the output a session works on is resolved once,
# when its grab starts, and pinned as an immutable OutputSnapshot. The grim
# grab, the freeze overlay's monitor and the slurp crop bounds all use that
# same snapshot, so a focus change mid-session cannot move the menu to another
# output. width/height are the layout size (sway "rect"), which the crop uses.
@dataclass(frozen=True)
class OutputSnapshot:
    name: str
    width: int
    height: int
    scale: float
    x: int = 0
    y: int = 0

    @classmethod
    def from_sway(cls, o):
        """Build a snapshot from one swaymsg get_outputs entry (a copy is fine)."""
        if isinstance(o, cls):
            return o
        rect = o.get("rect") or {}
        mode = o.get("current_mode") or {}
        return cls(name=o["name"],
                   width=int(rect.get("width", mode.get("width", 0))),
                   height=int(rect.get("height", mode.get("height", 0))),
                   scale=float(o.get("scale", 1.0) or 1.0),
                   x=int(rect.get("x", 0)), y=int(rect.get("y", 0)))

    @property
    def rect(self):
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    def __getitem__(self, key):
        # lets the crop helpers keep using output["name"] / output.get("rect")
        if key == "rect":
            return self.rect
        return getattr(self, key)

    def get(self, key, default=None):
        try:
            return self[key]
        except AttributeError:
            return default


def pick_focused(outs):
    """The focused (or first active) output entry from swaymsg data, or None."""
    active = [o for o in outs if o.get("active", True)]
    for o in active:
        if o.get("focused"):
            return o
    return active[0] if active else None


def _early_toggle_closes():
    """True if another capture menu is open (this call will just close it)."""
    return _running_menu_pid() is not None


def _start_early_grab():
    if os.environ.get("CAPTURE_MENU_NO_FREEZE") or "--list" in sys.argv or _early_toggle_closes():
        return
    try:
        outs = json.loads(subprocess.run(["swaymsg", "-t", "get_outputs"], capture_output=True,
                                         text=True, timeout=5).stdout)
        out = pick_focused(outs)
        if not out:
            return
        out = OutputSnapshot.from_sway(out)     # pinned for the whole session
        # frame comes back on a pipe and stays in memory (no temp file)
        _PRE["proc"] = subprocess.Popen(["grim", "-t", "ppm", "-o", out.name, "-"],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        _PRE["output"] = out
    except Exception:
        _PRE["proc"] = None


_CLIENT = False
if "--daemon" not in sys.argv and "--list" not in sys.argv:
    try:
        import socket as _socket
        if os.path.exists(DAEMON_SOCK):
            _c = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            _c.settimeout(0.5)
            _c.connect(DAEMON_SOCK)
            _CLIENT = True
    except OSError:
        _CLIENT = False
if not _CLIENT and "--daemon" not in sys.argv:
    _start_early_grab()

if _CLIENT:
    try:
        _c.sendall(json.dumps({"dry_run": "--dry-run" in sys.argv,
                               "close_after": (float(sys.argv[sys.argv.index("--close-after") + 1])
                                               if "--close-after" in sys.argv else 0)}).encode() + b"\n")
        _c.close()
    except (OSError, ValueError, IndexError):
        os._exit(1)      # helper did not take it: let the binding fall back
    os._exit(0)


import gi
gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gtk, Gdk, GLib, Gio, GtkLayerShell, GdkPixbuf

# Unix signal sources: GLibUnix.signal_add where available, else the old GLib one.
try:
    gi.require_version("GLibUnix", "2.0")
    from gi.repository import GLibUnix
    signal_add = GLibUnix.signal_add
except (ImportError, ValueError):
    signal_add = GLib.unix_signal_add

# Every external program is launched directly (argv lists), never through a shell.
UPLOAD_CMD = ["curl", "-fsS", "-F", "file=@-;filename=.png", "https://x0.at/"]
# Fallback screenshots (no freeze / failed grab) use grim and slurp directly.
# The whole-output form below is generic (all outputs); at run time the pinned
# or focused output is captured when known.
SHOT_OUT = ["grim", "-"]
SHOT_AREA = ["slurp", "-d", "->", "grim", "-g", "<selection>", "-"]
SWAPPY_CMD = ["swappy", "-f", "-"]
GSR = "gsr-ui-cli"

# (section, [(id, key keyval, key label, icon, title, description, command)])
SECTIONS = [
    ("Screenshot", [
        ("shot-screen", "o", "o", "video-display", "Whole screen",
         "Captures the whole monitor and opens it in Swappy so you can mark it up, copy or save it.",
         " ".join(SHOT_OUT + ["|"] + SWAPPY_CMD)),
        ("shot-area", "p", "p", "image-crop", "Pick an area",
         "Drag a box (or click a window) to capture just that part, then edit it in Swappy.",
         " ".join(SHOT_AREA + ["|"] + SWAPPY_CMD)),
        ("up-screen", "O", "⇧ O", "cloud-upload", "Share whole screen",
         "Uploads a whole-screen shot to x0.at (public link) and copies the link to your clipboard.",
         " ".join(SHOT_OUT + ["|"] + UPLOAD_CMD)),
        ("up-area", "P", "⇧ P", "send-to", "Share an area",
         "Pick an area, upload it to x0.at (public link) and copy the link to your clipboard.",
         " ".join(SHOT_AREA + ["|"] + UPLOAD_CMD)),
    ]),
    ("Record video", [
        ("rec-screen", "r", "r", "record-desktop", "Record screen",
         "Starts recording the whole screen with GPU Screen Recorder. Press again to stop and save.",
         f"{GSR} toggle-record"),
        ("rec-area", "R", "⇧ R", "view-fullscreen", "Record an area",
         "Drag a box first, then only that area is recorded. Press again to stop and save.",
         f"{GSR} toggle-record-region"),
        ("rec-window", "w", "w", "window-new", "Record a window",
         "A picker pops up; choose the window to record. Press again to stop and save.",
         f"{GSR} toggle-record-window"),
        ("rec-pause", "space", "Space", "media-playback-pause", "Pause / resume",
         "Pauses the current recording without ending it; press again to carry on.",
         f"{GSR} toggle-pause"),
    ]),
    ("Instant replay", [
        ("replay-save", "s", "s", "document-save", "Save replay",
         "Saves the replay buffer (the last few minutes you just played) as a video. Needs replay on.",
         f"{GSR} replay-save"),
        ("replay-1min", "m", "m", "document-open-recent", "Save last minute",
         "Saves only the last 60 seconds from the replay buffer. Needs replay on.",
         f"{GSR} replay-save-1-min"),
        ("replay-toggle", "S", "⇧ S", "media-playlist-repeat", "Replay on / off",
         "Turns the always-on replay buffer on or off. It must be on for Save replay to work.",
         f"{GSR} toggle-replay"),
        ("panel", "g", "g", "gpu-screen-recorder", "Recorder panel",
         "Opens the GPU Screen Recorder panel with all its settings (quality, folders, audio).",
         f"{GSR} toggle-show"),
    ]),
]
ENTRIES = {e[0]: e for _, es in SECTIONS for e in es}
KEYMAP = {e[1]: e for e in ENTRIES.values()}

SHOT_KINDS = {"shot-screen": "screen", "up-screen": "screen",
              "shot-area": "area", "up-area": "area"}

CSS = b"""
window.capture-overlay { background-color: rgba(0, 0, 0, 0.35); }
.card {
  background-color: rgba(34, 34, 34, 0.88);
  border: 1px solid rgba(255, 255, 255, 0.07);
  border-radius: 16px;
  padding: 22px 26px 18px 26px;
  box-shadow: 0 8px 30px rgba(0,0,0,0.5);
}
.title { color: #e8dede; font-size: 18pt; font-weight: bold; }
.pill { border-radius: 10px; padding: 3px 10px; font-size: 9.5pt; font-weight: bold; }
.pill.off { background-color: rgba(255,255,255,0.07); color: #9a9090; }
.pill.on  { background-color: rgba(76, 200, 120, 0.22); color: #8fe3a8; }
.pill.rec { background-color: rgba(240, 84, 76, 0.85); color: #ffffff; }
.section { color: #F0544C; font-size: 10pt; font-weight: bold; letter-spacing: 1px; margin-top: 8px; }
button.tile {
  background-image: none;
  background-color: rgba(255, 255, 255, 0.045);
  border: 1px solid rgba(255, 255, 255, 0.05);
  border-radius: 12px;
  box-shadow: none;
  padding: 10px 8px 8px 8px;
  min-width: 168px;
  min-height: 108px;
}
button.tile:hover, button.tile:focus {
  background-color: rgba(240, 84, 76, 0.16);
  border-color: rgba(240, 84, 76, 0.75);
}
button.tile:active { background-color: rgba(240, 84, 76, 0.32); }
.tile-label { color: #e6dddd; font-size: 11pt; }
.key {
  background-color: rgba(255, 255, 255, 0.10);
  color: #f2eaea;
  border-radius: 6px;
  padding: 1px 7px;
  font-family: monospace;
  font-size: 9pt;
  font-weight: bold;
}
button.tile:hover .key, button.tile:focus .key { background-color: rgba(240, 84, 76, 0.9); color: #fff; }
.desc { color: #bfb3b3; font-size: 10.5pt; min-height: 22px; }
.hint { color: #7d7373; font-size: 9pt; }
tooltip.background, tooltip { background-color: rgba(26,26,26,0.95); color: #d8d0d0; border-radius: 8px; }
"""

_HELPER_LOCK_FD = None     # kept open while this process is the helper


def acquire_helper_lock(path=None):
    """Become the one helper, or return None if another process already is.

    An flock on capture-menu.lock, held (fd kept open) for the helper's whole
    lifetime and released by the kernel when it exits, so a crashed helper
    never leaves a stale lock. Unlike probe-then-unlink-then-bind on the
    socket, two helpers starting at the same moment cannot both win.
    """
    global _HELPER_LOCK_FD
    import fcntl
    fd = os.open(path or HELPER_LOCK, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None       # another helper holds it
    except OSError:
        os.close(fd)
        raise             # real error (permissions, ...): do not pretend contention
    _HELPER_LOCK_FD = fd
    return fd


def focused_output():
    """The focused (or first active) output as an OutputSnapshot, or None."""
    try:
        outs = json.loads(subprocess.run(["swaymsg", "-t", "get_outputs"], capture_output=True,
                                         text=True, timeout=5).stdout)
    except Exception:
        return None
    out = pick_focused(outs)
    return OutputSnapshot.from_sway(out) if out else None


def pin_output():
    """The output pinned for this session: the early grab's snapshot if the
    early grab ran, otherwise resolve it now (once). Never re-queried later."""
    if _PRE["proc"] is not None and _PRE["output"] is not None:
        return OutputSnapshot.from_sway(_PRE["output"])
    return focused_output()


def ppm_pixbuf(data):
    """GdkPixbuf straight from grim's binary PPM bytes (no file, no image loader)."""
    try:
        if not data or data[:2] != b"P6":
            return None
        fields, i = [], 2
        while len(fields) < 3:
            while data[i:i + 1].isspace():
                i += 1
            j = i
            while not data[j:j + 1].isspace():
                j += 1
            fields.append(int(data[i:j]))
            i = j
        w, h, maxval = fields
        i += 1                                  # single whitespace after maxval
        if maxval != 255 or len(data) < i + w * h * 3:
            return None
        return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data[i:i + w * h * 3]),
                                               GdkPixbuf.Colorspace.RGB, False, 8, w, h, w * 3)
    except (ValueError, IndexError):
        return None


def grab_output(name):
    """Fallback grab: grim the output into memory. Returns a GdkPixbuf or None."""
    try:
        r = subprocess.run(["grim", "-t", "ppm", "-o", name, "-"], capture_output=True, timeout=10)
        if r.returncode == 0:
            return ppm_pixbuf(r.stdout)
        print(f"capture-menu: grim failed: {r.stderr.decode(errors='replace').strip()}", file=sys.stderr)
    except Exception as exc:
        print(f"capture-menu: grim failed: {exc}", file=sys.stderr)
    return None


def _monitors(display):
    return [display.get_monitor(i) for i in range(display.get_n_monitors())]


def _unique(matches):
    """The single match, or None if there are none or more than one (ambiguous)."""
    return matches[0] if len(matches) == 1 else None


def match_gdk_monitor(display, output):
    """The GDK monitor showing output (an OutputSnapshot), or None.

    1. Connector name, if the monitor exposes one (GTK3 Gdk.Monitor has no
       get_connector; kept for monitors that do). Exact and unique.
    2. Otherwise full logical geometry (x, y, width, height): sway's output
       "rect" and GTK3 Gdk.Monitor.get_geometry() are both in logical layout
       coordinates. Exact match first, then within 1 px for fractional scaling.
    Several monitors matching (mirrored outputs on the same rectangle) is
    ambiguous and gives None, as does no match. The monitor model name is
    never used as identity (e.g. DP-2 is "LG ULTRAWIDE").
    """
    if display is None or output is None:
        return None
    try:
        mons = _monitors(display)
        named = []
        for m in mons:
            get_conn = getattr(m, "get_connector", None)
            if callable(get_conn):
                conn = get_conn()
                if conn:
                    named.append((m, conn))
        if named:
            hits = [m for m, conn in named if conn == output.name]
            if hits:
                return _unique(hits)
            # connectors known but none is this output: fall through to geometry
        geoms = []
        for m in mons:
            g = m.get_geometry()
            geoms.append((m, (g.x, g.y, g.width, g.height)))
        want = (output.x, output.y, output.width, output.height)
        exact = [m for m, g in geoms if g == want]
        if exact:
            return _unique(exact)
        near = [m for m, g in geoms if all(abs(a - b) <= 1 for a, b in zip(g, want))]
        return _unique(near)
    except Exception:
        return None


class Freeze(Gtk.Window):
    """Fullscreen frozen picture of one output, below the menu."""
    def __init__(self, pixbuf, output):
        super().__init__()
        self.pixbuf = pixbuf
        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_namespace(self, "capture-freeze")
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                     GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(self, edge, True)
        GtkLayerShell.set_exclusive_zone(self, -1)
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
        # only pin the monitor when exactly one GDK monitor matches the output
        mon = match_gdk_monitor(Gdk.Display.get_default(),
                                output if isinstance(output, OutputSnapshot)
                                else OutputSnapshot.from_sway(output) if output else None)
        if mon is not None:
            GtkLayerShell.set_monitor(self, mon)
        self.area = Gtk.DrawingArea()
        self.area.connect("draw", self.on_draw)
        self.add(self.area)

    def on_draw(self, _w, cr):
        aw, ah = self.area.get_allocated_width(), self.area.get_allocated_height()
        pw, ph = self.pixbuf.get_width(), self.pixbuf.get_height()
        if pw and ph and (aw != pw or ah != ph):
            cr.scale(aw / pw, ah / ph)
        Gdk.cairo_set_source_pixbuf(cr, self.pixbuf, 0, 0)
        cr.paint()
        return False

    def present_now(self):
        """Render and commit the frozen picture without waiting on timers."""
        gdkwin = self.get_window()
        if gdkwin is not None:
            self.area.draw(gdkwin.cairo_create())
        disp = Gdk.Display.get_default()
        if disp is not None:
            disp.flush()

    def lift(self):
        self.hide()
        self.destroy()


def wait_menu_gone(win):
    """After the menu hid itself: process the unmap, then round-trip to the
    compositor so the unmap is committed before slurp maps its overlay."""
    try:
        for _ in range(20):
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            if not win.get_mapped():
                break
        disp = Gdk.Display.get_default()
        if disp is not None:
            disp.flush()
            disp.sync()
    except Exception:
        pass


def select_area():
    """slurp over the frozen picture; returns (x, y, w, h) in layout coords or None."""
    try:
        r = subprocess.run(["slurp", "-d"], capture_output=True, text=True)
    except Exception:
        return None
    txt = r.stdout.strip()
    if r.returncode != 0 or not txt:
        return None
    try:
        pos, size = txt.split()
        x, y = (int(v) for v in pos.split(","))
        w, h = (int(v) for v in size.split("x"))
    except ValueError:
        return None
    return (x, y, w, h) if w > 0 and h > 0 else None


def on_output(output, geom):
    """True if the selection overlaps the frozen output's layout rectangle."""
    rect = output.get("rect", {})
    rx, ry = rect.get("x", 0), rect.get("y", 0)
    x, y, w, h = geom
    return (x < rx + rect.get("width", 0) and x + w > rx
            and y < ry + rect.get("height", 0) and y + h > ry)


def crop_frozen(pixbuf, output, geom, dest):
    """Crop the frozen output picture to a slurp geometry (layout coords)."""
    rect = output.get("rect", {})
    lw, lh = max(1, rect.get("width", 1)), max(1, rect.get("height", 1))
    pw, ph = pixbuf.get_width(), pixbuf.get_height()
    fx, fy = pw / lw, ph / lh          # pixels per layout unit (scale, etc.)
    x, y, w, h = geom
    x0 = int(round((x - rect.get("x", 0)) * fx))
    y0 = int(round((y - rect.get("y", 0)) * fy))
    x1 = int(round((x - rect.get("x", 0) + w) * fx))
    y1 = int(round((y - rect.get("y", 0) + h) * fy))
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(pw, x1), min(ph, y1)
    if x1 <= x0 or y1 <= y0:
        return False
    try:
        ok = pixbuf.new_subpixbuf(x0, y0, x1 - x0, y1 - y0).savev(dest, "png", [], [])
    except Exception:
        ok = False
    return bool(ok)


def recorder_state():
    """Cheap check of gpu-screen-recorder children: (replay_on, recording)."""
    # Reads only /proc/<pid>/comm for every process, and the cmdline only of
    # gpu-screen-recorder itself. pgrep -a / -f read every process's cmdline,
    # which stalls for seconds when a big process is swapped out.
    replay = recording = False
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return None, None
    for pid in pids:
        try:
            with open(f"/proc/{pid}/comm") as f:
                if f.read().strip() != "gpu-screen-reco":
                    continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                a = f.read().decode(errors="replace").split(chr(0))
        except OSError:
            continue
        if "-r" in a:
            replay = True          # replay buffer (it also has -o <folder>)
        elif "-o" in a:
            recording = True       # a recording (or stream) writes to -o
    return replay, recording


class Menu(Gtk.Window):
    def __init__(self, dry_run, loop=None):
        super().__init__()
        self.dry_run = dry_run
        self.loop = loop
        self.chosen = None
        self.get_style_context().add_class("capture-overlay")
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual:
            self.set_visual(visual)
        self.set_app_paintable(False)

        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_namespace(self, "capture-menu")
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                     GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(self, edge, True)
        GtkLayerShell.set_exclusive_zone(self, -1)
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.EXCLUSIVE)

        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(screen, prov, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)

        self.connect("key-press-event", self.on_key)
        self.connect("button-press-event", lambda *_: self.close_menu())

        card_eb = Gtk.EventBox()           # swallow clicks on the card itself
        card_eb.connect("button-press-event", lambda *_: True)
        card_eb.set_halign(Gtk.Align.CENTER)
        card_eb.set_valign(Gtk.Align.CENTER)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.get_style_context().add_class("card")
        card_eb.add(card)
        self.add(card_eb)

        head = Gtk.Box(spacing=10)
        title = Gtk.Label(label="Capture")
        title.get_style_context().add_class("title")
        head.pack_start(title, False, False, 0)
        # status pills start neutral; refresh_recorder_state() fills them in
        self.pills = Gtk.Box(spacing=6)
        self.pills.pack_start(self.pill("Recorder status…", "off"), False, False, 0)
        head.pack_end(self.pills, False, False, 0)
        self.replay_tiles = []
        card.pack_start(head, False, False, 0)

        self.first_btn = None
        for name, entries in SECTIONS:
            lab = Gtk.Label(label=name.upper(), xalign=0)
            lab.get_style_context().add_class("section")
            card.pack_start(lab, False, False, 0)
            row = Gtk.Box(spacing=10, homogeneous=True)
            for e in entries:
                row.pack_start(self.tile(e), True, True, 0)
            card.pack_start(row, False, False, 0)

        self.desc = Gtk.Label(label="Hover or arrow to a tile for details.", xalign=0)
        self.desc.set_line_wrap(True)
        self.desc.set_max_width_chars(80)
        self.desc.get_style_context().add_class("desc")
        card.pack_start(self.desc, False, False, 6)
        hint = Gtk.Label(label="Click a tile or press its key  ·  arrows + Enter also work  ·  Esc or click outside to close",
                         xalign=0.5)
        hint.get_style_context().add_class("hint")
        card.pack_start(hint, False, False, 0)
        self.default_desc = self.desc.get_text()

    def refresh_recorder_state(self):
        """Check the recorder in the background; update the pills on the GTK thread."""
        gen = getattr(self, "generation", None)

        def work():
            try:
                state = recorder_state()
            except Exception:
                state = (None, None)
            GLib.idle_add(self.show_recorder_state, *state, gen)
        threading.Thread(target=work, daemon=True).start()

    def show_recorder_state(self, replay, recording, generation=None):
        if self.loop is not None and not self.loop.is_running():
            return False                      # menu already closed
        if generation is not None and not session_valid(generation):
            return False                      # belongs to an earlier session
        for c in self.pills.get_children():
            self.pills.remove(c)
        if replay is None:
            self.pills.pack_start(self.pill("Recorder status unavailable", "off"), False, False, 0)
        else:
            if recording:
                self.pills.pack_start(self.pill("● Recording", "rec"), False, False, 0)
            self.pills.pack_start(self.pill("Replay buffer: " + ("on" if replay else "off"),
                                            "on" if replay else "off"), False, False, 0)
            if replay is False:
                for b, desc in self.replay_tiles:
                    b.set_tooltip_text(desc + "  (Replay is off right now; turn it on with ⇧ S first.)")
        self.pills.show_all()
        return False

    def pill(self, text, kind):
        l = Gtk.Label(label=text)
        l.get_style_context().add_class("pill")
        l.get_style_context().add_class(kind)
        return l

    def tile(self, e):
        eid, _kv, keylab, icon, title, desc, _cmd = e
        b = Gtk.Button()
        if eid in ("replay-save", "replay-1min"):
            self.replay_tiles.append((b, desc))
        b.get_style_context().add_class("tile")
        b.set_relief(Gtk.ReliefStyle.NONE)
        b.set_tooltip_text(desc)
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        img = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.DIALOG)
        img.set_pixel_size(44)
        v.pack_start(img, False, False, 0)
        lbl = Gtk.Label(label=title)
        lbl.get_style_context().add_class("tile-label")
        v.pack_start(lbl, False, False, 0)
        k = Gtk.Label(label=keylab)
        k.get_style_context().add_class("key")
        k.set_halign(Gtk.Align.CENTER)
        v.pack_start(k, False, False, 0)
        b.add(v)
        b.connect("clicked", lambda *_: self.pick(eid))
        b.connect("enter-notify-event", lambda *_: self.desc.set_text(desc) or False)
        b.connect("focus-in-event", lambda *_: self.desc.set_text(desc) or False)
        if self.first_btn is None:
            self.first_btn = b
        return b

    def on_key(self, _w, ev):
        name = Gdk.keyval_name(ev.keyval) or ""
        if name == "Escape" or name == "Print":
            self.close_menu()
            return True
        if ev.state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK):
            return False
        e = KEYMAP.get(name)
        if e:
            self.pick(e[0])
            return True
        return False   # arrows / Tab / Enter fall through to the focused tile

    def pick(self, eid):
        gen = getattr(self, "generation", None)
        if gen is not None and not session_ready(gen):
            return                    # freeze not presented yet: ignore action
        self.chosen = eid
        self.close_menu()

    def close_menu(self):
        self.hide()
        if self.loop is not None:
            self.loop.quit()
        else:
            Gtk.main_quit()
        return True


REC_DELAY_S = 0.25     # let the overlay disappear before gsr looks at the screen


def spawn(argv, stdin=subprocess.DEVNULL):
    """Start a detached program; it keeps running after the menu exits."""
    return subprocess.Popen(argv, stdin=stdin, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)


def notify(summary, body=""):
    try:
        spawn(["notify-send", "-a", "Capture", summary, body])
    except OSError:
        pass


def entry_description(eid, output=None):
    """Human-readable description of what an entry runs (dry-run output)."""
    kind = SHOT_KINDS.get(eid)
    if kind is None:
        return " ".join(entry_argv(eid))
    sink = " ".join(UPLOAD_CMD if eid.startswith("up-") else SWAPPY_CMD)
    if kind == "area":
        return "slurp -d (cancel: nothing) -> grim -g <selection> - | " + sink
    if output is None:
        output = focused_output()
    grab = f"grim -o {output['name']} -" if output is not None else "grim -"
    return f"{grab} | {sink}"


def entry_argv(eid):
    """argv for a recorder entry."""
    return ENTRIES[eid][6].split()


def run_entry(eid, dry_run, output=None):
    if dry_run:
        print(f"[dry-run] {eid}: {entry_description(eid, output)}", flush=True)
        return
    if eid in SHOT_KINDS:
        fallback_shot(eid, output)
        return
    argv = entry_argv(eid)
    # small delay so the overlay is gone before gsr looks at the screen; entries
    # that don't capture the screen right away run at once
    if eid in ("rec-screen", "rec-area", "rec-window"):
        time.sleep(REC_DELAY_S)
    spawn(argv)


def fallback_shot(eid, output=None):
    """No freeze / failed grab: capture now with grim (after slurp for areas),
    then hand the PNG to swappy or the upload, like a frozen shot."""
    if SHOT_KINDS[eid] == "area":
        try:
            r = subprocess.run(["slurp", "-d"], capture_output=True, text=True)
        except OSError:
            return
        geom = r.stdout.strip()
        if r.returncode != 0 or not geom:
            return                    # cancelled: capture nothing
        grab = ["grim", "-g", geom, "-"]
    else:
        if output is None:
            output = focused_output()
        grab = ["grim", "-o", output["name"], "-"] if output is not None else ["grim", "-"]
    fd, dest = tempfile.mkstemp(prefix="capture-menu-shot-", suffix=".png", dir=RUNTIME)
    ok = False
    try:
        with os.fdopen(fd, "wb") as f:
            ok = subprocess.run(grab, stdout=f, stderr=subprocess.DEVNULL).returncode == 0
    except Exception as exc:
        print(f"capture-menu: screenshot failed: {exc}", file=sys.stderr)
    if not ok:
        _unlink(dest)
        return
    run_frozen_shot(eid, dest, False)


def run_frozen_shot(eid, image, dry_run):
    """Screenshot entries: use the PNG file IMAGE, never re-grab. The file is
    removed right after the reader is started (it keeps its open fd)."""
    upload = eid.startswith("up-")
    if dry_run:
        sink = " ".join(UPLOAD_CMD if upload else SWAPPY_CMD)
        print(f"[dry-run] {eid} (frozen): {sink} < {image}", flush=True)
        _unlink(image)
        return
    if upload:
        upload_shot(image)
        return
    try:
        with open(image, "rb") as f:
            spawn(SWAPPY_CMD, stdin=f)
    finally:
        _unlink(image)


def upload_done(rc, out, err=""):
    """Upload finished: copy the link and notify, or notify the failure."""
    url = (out or "").strip()
    if rc == 0 and url.startswith(("http://", "https://")) and len(url.split()) == 1:
        try:
            spawn(["wl-copy", "--", url])
        except OSError:
            pass
        notify("Screenshot uploaded", url)
        return True
    detail = (err or "").strip() or (f"unexpected response: {url}" if url else f"curl exit status {rc}")
    notify("Screenshot upload failed", detail)
    return False


def upload_shot(image):
    """Upload IMAGE to x0.at. In the helper (GLib main loop running) curl runs
    asynchronously; otherwise wait for it here, after the menu has closed."""
    try:
        f = open(image, "rb")
    except OSError:
        _unlink(image)
        notify("Screenshot upload failed", "could not read the screenshot")
        return
    if Gtk.main_level() > 0:
        try:
            launcher = Gio.SubprocessLauncher.new(
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
            launcher.take_stdin_fd(os.dup(f.fileno()))   # launcher owns its copy
            proc = launcher.spawnv(UPLOAD_CMD)
        except Exception as exc:
            f.close()
            _unlink(image)
            upload_done(-1, "", str(exc))
            return
        f.close()
        _unlink(image)                # curl holds the inherited fd

        def done(proc, res):
            try:
                _, out, err = proc.communicate_utf8_finish(res)
                status = proc.get_exit_status() if proc.get_if_exited() else -1
                upload_done(status, out, err)
            except Exception as exc:
                upload_done(-1, "", str(exc))
        proc.communicate_utf8_async(None, None, done)
        return
    try:
        r = subprocess.run(UPLOAD_CMD, stdin=f, capture_output=True, text=True)
        rc, out, err = r.returncode, r.stdout, r.stderr
    except Exception as exc:
        rc, out, err = -1, "", str(exc)
    finally:
        f.close()
        _unlink(image)
    upload_done(rc, out, err)


# Persistent helper (--daemon): GTK is already loaded, so a request only pays
# for the grab and drawing the frozen picture, like GSR's resident region
# selector. Each request runs the same menu code as a direct start.
_SESSION = {"open": False}


# Session generation (2026-12-18): one counter that says which menu session is
# current. A session takes the next number when it starts (session_begin) and
# closing it moves the counter on (session_close), so every callback scheduled
# by that session (recorder status, --close-after, the queued start) carries an
# old number and does nothing if it arrives late. A second Print while the menu
# is open still just closes it.
def session_begin():
    """Start a new session; returns its generation."""
    _SESSION["generation"] = _SESSION.get("generation", 0) + 1
    _SESSION["closed"] = False
    _SESSION.update(state="STARTING", frame_ready=False, presented=False, no_freeze=False,
                    presentation_confirmed=False, degraded_ready=False)
    return _SESSION["generation"]


def session_close():
    """End the current session (if any); its generation becomes stale."""
    if not _SESSION.get("closed", True):
        _SESSION["generation"] = _SESSION.get("generation", 0) + 1
        _SESSION["closed"] = True
        _SESSION["state"] = "CLOSED"
    cancel_present_timeout()


def session_valid(generation):
    """True if generation is the current session and it has not closed."""
    return (generation is not None and generation == _SESSION.get("generation", 0)
            and not _SESSION.get("closed", True))


def request_generation():
    """Generation a new request is queued under (the last one handed out)."""
    return _SESSION.get("generation", 0)


# Freeze readiness (2026-12-18), tied to the session generation:
#   IDLE -> STARTING -> FRAME_READY -> PRESENTED -> READY -> CLOSED
# FRAME_READY: the frozen frame is grabbed and loaded into the freeze surface.
# PRESENTED:   the freeze surface has been painted and its frame handed to the
#              compositor (GdkFrameClock "after-paint" of the freeze window).
# The menu accepts actions (tile keys, Enter, clicks on tiles) only in READY.
# Escape, Print and click-outside close the menu at any time.
# Without a freeze (CAPTURE_MENU_NO_FREEZE, or the grab failed) the session
# goes straight to READY.
#
# Caveat: GTK3 offers no Wayland presentation feedback (wp_presentation)
# without pywayland, so PRESENTED means "GTK painted the frame and flushed it
# to the compositor", not "the compositor confirmed it is on screen". GTK
# show()/map() alone is never treated as presentation.
#
# If the paint signal never arrives, a bounded fallback timeout
# (PRESENT_FALLBACK_MS) moves the session to READY_DEGRADED: the menu accepts
# actions, but presentation_confirmed stays False and degraded_ready is True.
# The timeout is generation-aware and cancelled when after-paint fires or the
# session closes.
PRESENT_FALLBACK_MS = 300
def _set_state(state):
    _SESSION["state"] = state


def session_state():
    return _SESSION.get("state", "IDLE")


def session_frame_ready(generation):
    """FRAME_READY milestone for this session generation."""
    if not session_valid(generation) or _SESSION.get("no_freeze"):
        return False
    _SESSION["frame_ready"] = True
    if session_state() == "STARTING":
        _set_state("FRAME_READY")
    _maybe_ready(generation)
    return True


def session_presented(generation):
    """PRESENTED milestone for this session generation (late calls ignored)."""
    if not session_valid(generation) or _SESSION.get("no_freeze"):
        return False
    _SESSION["presented"] = True
    _SESSION["presentation_confirmed"] = True
    cancel_present_timeout()
    if session_state() in ("STARTING", "FRAME_READY"):
        _set_state("PRESENTED")
    elif session_state() == "READY_DEGRADED":
        _SESSION["degraded_ready"] = False
        _set_state("READY")           # paint arrived after the fallback: confirmed now
    _maybe_ready(generation)
    return True


def session_present_timeout(generation):
    """Fallback: paint signal missing for PRESENT_FALLBACK_MS. Degraded-ready."""
    if _SESSION.get("present_timeout_gen") == generation:
        # only forget the timer if it is this generation's own timer
        _SESSION["present_timeout_id"] = None
        _SESSION["present_timeout_gen"] = None
    if not session_valid(generation) or _SESSION.get("no_freeze"):
        return False                  # closed, or belongs to an older session
    if _SESSION.get("presented") or session_state() in ("READY", "READY_DEGRADED"):
        return False
    _SESSION["degraded_ready"] = True
    _SESSION["presentation_confirmed"] = False
    _set_state("READY_DEGRADED")
    return False


def arm_present_timeout(generation):
    cancel_present_timeout()
    _SESSION["present_timeout_id"] = GLib.timeout_add(
        PRESENT_FALLBACK_MS, session_present_timeout, generation)
    _SESSION["present_timeout_gen"] = generation


def cancel_present_timeout():
    tid = _SESSION.get("present_timeout_id")
    if tid is not None:
        _SESSION["present_timeout_id"] = None
        _SESSION["present_timeout_gen"] = None
        try:
            GLib.source_remove(tid)
        except Exception:
            pass


def _maybe_ready(generation):
    if session_valid(generation) and _SESSION.get("frame_ready") and _SESSION.get("presented"):
        _set_state("READY")


def session_no_freeze_ready(generation):
    """No freeze surface in this session: the menu is usable right away."""
    if not session_valid(generation):
        return False
    _SESSION["no_freeze"] = True
    _set_state("READY")
    return True


def session_ready(generation):
    """True if this generation is the current, open session and READY
    (or READY_DEGRADED: usable, but presentation was never signalled)."""
    return session_valid(generation) and session_state() in ("READY", "READY_DEGRADED")


def watch_freeze_presented(freeze, generation):
    """Report PRESENTED once, after the freeze window's first finished paint.

    Uses the GdkFrameClock "after-paint" signal (emitted after GTK painted the
    frame). If the window has no frame clock, falls back to the freeze area's
    first "draw", which is still a paint, not show()/map().
    """
    done = {"v": False}

    def painted(*_a):
        if not done["v"]:
            done["v"] = True
            session_presented(generation)
        return False

    clock = None
    try:
        gdkwin = freeze.get_window()
        clock = gdkwin.get_frame_clock() if gdkwin is not None else None
    except Exception:
        clock = None
    if clock is not None:
        hid = clock.connect("after-paint", painted)
        entry = cleanup_add_handler(clock, hid)

        def disconnect(*_a):
            if entry[2]:
                return
            entry[2] = True
            try:
                clock.disconnect(hid)
            except Exception:
                pass
        freeze.connect("destroy", disconnect)
    else:
        freeze.area.connect_after("draw", painted)


def on_request(srv, source, _cond):
    try:
        conn, _ = srv.accept()
    except OSError:
        return True
    try:
        conn.settimeout(1)
        data = conn.recv(4096)
    except OSError:
        data = b""
    finally:
        conn.close()
    try:
        req = json.loads(data.decode() or "{}")
    except ValueError:
        req = {}
    if _SESSION["open"]:
        # second Print while the menu is open: close it (or cancel it
        # before it is shown)
        _SESSION["cancel"] = True
        session_close()
        win = _SESSION.get("win")
        if win is not None:
            win.close_menu()
        return True
    if _SESSION.get("pending"):
        return True
    _SESSION["pending"] = True
    _SESSION["pending_generation"] = request_generation()
    # run the session outside this callback, otherwise the socket watch
    # is not dispatched while the menu loop runs and a second Print
    # would only arrive after the menu closed
    GLib.idle_add(start_session, req, request_generation())
    return True

def start_session(req, generation=None):
    if generation is not None and generation != request_generation():
        # stale: clear "pending" only if it still belongs to this request,
        # never a newer request queued since
        if _SESSION.get("pending_generation") == generation:
            _SESSION["pending"] = False
        return False
    _SESSION["pending"] = False
    _SESSION["open"] = True
    _SESSION["cancel"] = False
    # grab right now, before building anything
    _PRE.update(proc=None, output=None)
    _start_early_grab()
    args = argparse.Namespace(dry_run=bool(req.get("dry_run")), list=False,
                              close_after=float(req.get("close_after") or 0),
                              daemon=False, no_daemon=True)
    try:
        run_session(args)
    except Exception as exc:
        print(f"capture-menu: session failed: {exc}", file=sys.stderr)
    finally:
        session_close()
        _SESSION["open"] = False
        _SESSION["win"] = None
        _PRE.update(proc=None, output=None)
    return False


def daemon_main():
    import socket
    if acquire_helper_lock() is None:
        print("capture-menu: helper already running", file=sys.stderr)
        return 0
    # We own the lock. A helper from an older version holds no lock: if one
    # answers on the socket, leave it alone.
    try:
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(1)
        probe.connect(DAEMON_SOCK)
        probe.close()
        print("capture-menu: helper already running", file=sys.stderr)
        return 0
    except OSError:
        pass
    try:
        os.remove(DAEMON_SOCK)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(DAEMON_SOCK)
    os.chmod(DAEMON_SOCK, 0o600)
    srv.listen(4)
    srv.setblocking(False)

    GLib.io_add_watch(srv.fileno(), GLib.IO_IN, lambda src, cond: on_request(srv, src, cond))
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal_add(GLib.PRIORITY_DEFAULT, sig, Gtk.main_quit)
    Gtk.main()
    try:
        os.remove(DAEMON_SOCK)
    except OSError:
        pass
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--close-after", type=float, default=0)
    ap.add_argument("--daemon", action="store_true", help="stay running and open the menu on request (fast)")
    ap.add_argument("--no-daemon", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.daemon:
        return daemon_main()

    if args.list:
        for sec, es in SECTIONS:
            for e in es:
                print(f"{sec:15} {e[2]:6} {e[4]:20} {e[6]}")
        return 0

    rc = run_session(args)
    # No helper was running: start one in the background for the next Print.
    if not args.no_daemon and not os.environ.get("CAPTURE_MENU_NO_HELPER"):
        try:
            subprocess.Popen([sys.executable, os.path.realpath(__file__), "--daemon"],
                             start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    return rc


def run_session(args):
    # Toggle: a second Print closes an open menu instead of stacking another.
    try:
        old = _running_menu_pid()
        if old is not None:
            os.kill(old, signal.SIGUSR1)
            return 0
    except OSError:
        pass
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))

    cleanup_reset()
    _CLEANUP["pidfile"] = True
    try:
        generation = session_begin()
        if _PRE["proc"] is not None:
            _CLEANUP["procs"].append(_PRE["proc"])

        # Freeze: grab the focused output BEFORE any overlay is drawn.
        frozen, output, freeze = None, None, None      # frozen: GdkPixbuf in memory
        output = pin_output()                          # pinned once for this session
        if not os.environ.get("CAPTURE_MENU_NO_FREEZE"):
            if _PRE["proc"] is not None:
                try:
                    data, _ = _PRE["proc"].communicate(timeout=10)
                    rc = _PRE["proc"].returncode
                except Exception:
                    _PRE["proc"].kill()
                    data, rc = b"", -1
                frozen = ppm_pixbuf(data) if rc == 0 else None
                data = None
                if frozen is None:
                    frozen = grab_output(output["name"])
            elif output:
                frozen = grab_output(output["name"])

        win = None
        try:
            if frozen is not None:
                try:
                    freeze = Freeze(frozen, output)
                    session_frame_ready(generation)
                    freeze.realize()      # creates the GdkWindow (not mapped yet)
                    watch_freeze_presented(freeze, generation)
                    arm_present_timeout(generation)
                    freeze.show_all()
                    # push the frozen picture to the compositor right away; the menu
                    # is mapped afterwards, so it still stacks above the freeze
                    freeze.present_now()
                except Exception as exc:
                    print(f"capture-menu: freeze failed: {exc}", file=sys.stderr)
                    freeze_lift(freeze)
                    freeze = None
                    cancel_present_timeout()
            loop = GLib.MainLoop()
            if freeze is None:
                session_no_freeze_ready(generation)
            if _SESSION.get("cancel"):
                session_close()           # second Print came before the menu was up
            win = Menu(args.dry_run, loop)
            win.generation = generation
            _SESSION["win"] = win
            if _SESSION.get("cancel") or not session_valid(generation):
                return 0                  # second Print came before the menu was up; cleanup destroys win
            # GLib signal sources (not signal.signal): a Python-level handler
            # would stay installed after the session and swallow SIGTERM in the
            # persistent helper.
            for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGUSR1):
                cleanup_add_source(signal_add(GLib.PRIORITY_DEFAULT, sig, win.close_menu))
            if args.close_after:
                def close_after_timeout(gen=generation, win=win):
                    if session_valid(gen):
                        win.close_menu()
                    return False
                cleanup_add_source(GLib.timeout_add(int(args.close_after * 1000), close_after_timeout))
            win.show_all()
            win.refresh_recorder_state()
            if freeze is not None:
                # keep the menu above the frozen picture
                win.present()
            if win.first_btn:
                win.first_btn.grab_focus()
                win.desc.set_text(win.default_desc)
            if loop is not None:
                loop.run()
            else:
                Gtk.main()

            chosen = win.chosen
            if chosen and frozen is not None and chosen in SHOT_KINDS:
                if SHOT_KINDS[chosen] == "screen":
                    freeze_lift(freeze)
                    freeze = None
                    shot = frozen_png(frozen)      # PNG only now, when a shot is taken
                    frozen = None
                    if shot:
                        run_frozen_shot(chosen, shot, args.dry_run)
                else:
                    # menu is gone, frozen picture stays up while slurp selects
                    wait_menu_gone(win)
                    geom = select_area()
                    freeze_lift(freeze)
                    freeze = None
                    if geom and not on_output(output, geom):
                        subprocess.Popen(["notify-send", "-a", "Capture", "Capture menu",
                                          "The selection was outside the frozen screen; nothing was saved."],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
                        geom = None
                    if geom:
                        fd, crop = tempfile.mkstemp(prefix="capture-menu-crop-", suffix=".png", dir=RUNTIME)
                        os.close(fd)
                        try:
                            cropped = crop_frozen(frozen, output, geom, crop)
                        except Exception:
                            cropped = False
                        if cropped:
                            run_frozen_shot(chosen, crop, args.dry_run)
                        else:
                            _unlink(crop)     # no orphan crop in RUNTIME
            elif chosen:
                # recording / replay / panel, or no frozen frame: lift first, old behaviour
                freeze_lift(freeze)
                freeze = None
                run_entry(chosen, args.dry_run, output)
        finally:
            _CLEANUP["freeze"] = freeze
            if win is not None:
                _CLEANUP["win"] = win
            cleanup_session()
            frozen = None
    finally:
        cleanup_session()
    return 0


def _unlink(path):
    """Remove a temp file, ignoring it being already gone or unremovable."""
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


def frozen_png(pixbuf):
    """The in-memory frozen frame written out as a PNG file. None on error."""
    dest = None
    try:
        fd, dest = tempfile.mkstemp(prefix="capture-menu-freeze-", suffix=".png", dir=RUNTIME)
        os.close(fd)
        if not pixbuf.savev(dest, "png", [], []):
            raise RuntimeError("saving the PNG failed")
        return dest
    except Exception as exc:
        print(f"capture-menu: could not convert frozen frame: {exc}", file=sys.stderr)
        _unlink(dest)                 # no orphan PNG in RUNTIME
        return None


# Idempotent cleanup (2026-12-18): every resource a session takes is registered
# here and released at most once, however many times cleanup runs and whichever
# way the session ends (action, Escape, second Print, error, timeout).
_CLEANUP = {"done": True, "freeze": None, "win": None, "sources": [], "handlers": [],
            "procs": [], "paths": [], "pidfile": False}


def cleanup_reset():
    """Start tracking a new session's resources."""
    _CLEANUP.update(done=False, freeze=None, win=None, sources=[], handlers=[],
                    procs=[], paths=[], pidfile=False)


def cleanup_add_source(sid):
    if sid is not None:
        _CLEANUP["sources"].append(sid)
    return sid


def cleanup_add_handler(obj, hid):
    """A signal handler (e.g. frame clock) to disconnect at cleanup."""
    entry = [obj, hid, False]
    _CLEANUP["handlers"].append(entry)
    return entry


def cleanup_session():
    """Release everything this session holds, at most once. Safe to call again."""
    if _CLEANUP["done"]:
        return False
    _CLEANUP["done"] = True
    session_close()                       # also cancels the presentation timeout
    cancel_present_timeout()
    for sid in _CLEANUP["sources"]:
        try:
            GLib.source_remove(sid)
        except Exception:
            pass
    _CLEANUP["sources"] = []
    for h in _CLEANUP["handlers"]:
        obj, hid, disconnected = h
        if not disconnected:
            h[2] = True
            try:
                obj.disconnect(hid)
            except Exception:
                pass
    _CLEANUP["handlers"] = []
    for proc in _CLEANUP["procs"]:
        try:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except Exception:
                    proc.kill()
                    proc.wait(timeout=1)
        except Exception:
            pass
    _CLEANUP["procs"] = []
    for path in _CLEANUP["paths"]:
        try:
            if path:
                os.remove(path)
        except OSError:
            pass
    _CLEANUP["paths"] = []
    freeze, win = _CLEANUP["freeze"], _CLEANUP["win"]
    _CLEANUP["freeze"] = _CLEANUP["win"] = None
    if win is not None:
        try:
            win.destroy()
        except Exception:
            pass
    freeze_lift(freeze)                   # hides and destroys the freeze once
    if _CLEANUP["pidfile"]:
        _CLEANUP["pidfile"] = False
        try:
            if int(open(PIDFILE).read().strip()) == os.getpid():
                os.remove(PIDFILE)
        except (OSError, ValueError):
            pass
    _SESSION["win"] = None
    _PRE.update(proc=None, output=None)
    return True


def freeze_lift(freeze):
    if freeze is None:
        return
    try:
        freeze.lift()
        for _ in range(10):
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.01)
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())
