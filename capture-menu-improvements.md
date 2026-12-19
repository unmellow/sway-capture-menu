> **Historical planning notes (2026-12-18).** Priorities 1–6 described in this
> project have since been implemented (session generations, single-instance
> helper lock, pinned output identity, freeze readiness with fallback timeout,
> idempotent cleanup, and the fault-injection matrix). Some earlier proposals
> in this file — notably focusing/raising an open menu on a second Print, and
> splitting the code into a package of modules — were superseded by the current
> design: everything stays in the single file `capture-menu.py`, and a second
> Print closes the open menu. Treat this document as history, not as the
> current instruction list.

# Instructions: Improving, Git-ifying, and Packaging the Sway Capture Menu

**For: manager chan**  
**From: Grok (based on chat history + adversarial review)**  
**Date: 2026-12-18**

## 1. Context from the chat with manager chan

The capture menu is a single Python + GTK3 script (`~/.config/sway/scripts/capture-menu.py`, ~550–900 lines) that:

- Uses `gtk-layer-shell` to float a menu over the Sway desktop on the Print key.
- Freezes the focused output by capturing a raw frame with `grim -o <output>` before showing the menu.
- Keeps a small resident helper/daemon after the first launch so subsequent Print presses are fast (~0.2 s).
- Provides actions for full-screen shot, area select (`slurp`), upload, recording/replay via `gsr-ui-cli`, etc.
- Has a fallback pure-Sway keyboard mode if the script fails to start.
- Keybinding lives in `~/.config/sway/config.d/60-capture-keys.conf`.

Recent work fixed startup delay (process scans under swap), removed temporary PNG files for the freeze, made cleanup cleaner, and improved the handoff to `slurp`.

The pasted adversarial review turns those lifecycle and race concerns into executable contracts and tests. The goal of this document is to turn that review into concrete next steps, extract the project into a proper Git repository, push it to GitHub, and produce an Arch package with every dependency listed explicitly.

## 2. Current architecture (as understood)

Logical pieces already present or easy to separate:

- **Capture controller / Session** — owns lifecycle, generation numbers, state transitions.
- **Output resolver** — focused output identity (name, size, scale).
- **Freeze manager** — frame acquisition and presentation.
- **GTK adapter** — signals, layer-shell surface, menu widgets.
- **Process / helper manager** — daemon ownership, single-instance lock or socket.

The script already uses a generation/validity check for stale callbacks and has a resident helper.

## 3. Concrete instructions to implement the review improvements

Do these in order. Each item is a small, testable change.

### Priority 1 — Stale callback invalidation (already partially present)
1. Make the generation number the single source of truth.
2. Every async callback (GLib idle/timeout, grim completion, subprocess, socket, layer-shell configure) must capture the generation at schedule time and call `session.valid(generation)` before mutating anything.
3. `close()` must increment generation and move to `CLOSED`/`FAILED`.
4. Add the two tests from the review:
   - `test_stale_frame_callback_cannot_open_menu`
   - `test_old_callback_cannot_mutate_new_session`

### Priority 2 — Single-instance ownership
1. Prefer a Unix-domain socket or `fcntl` lock held for the lifetime of the owner (keep the FD open).
2. Second Print while active should focus the existing menu (or the policy you choose: ignore, toggle, etc.). Document the policy.
3. Add:
   - Real OS-level lock test (`test_only_one_process_owns_menu`).
   - Threaded simultaneous launch test (`test_simultaneous_launches_have_one_owner`).

### Priority 3 — Output identity preservation
1. Capture an immutable `OutputSnapshot` (name, width, height, scale) at session start.
2. Pass that same object to both `grim -o` and the layer-shell configuration. Never re-query the focused output mid-session.
3. Test that a focus change during acquisition does not change the pinned output.
4. Assert the exact `grim` argument list contains the pinned output name.

### Priority 4 — Freeze readiness ordering
1. Define two milestones: `FRAME_READY` and `PRESENTED`.
2. Menu must not accept actions until both are true (or the chosen presentation milestone).
3. Do not treat GTK `map`/`show` as compositor presentation.
4. Use a fake scheduler in tests so event order is explicit.

### Priority 5 — Idempotent cleanup
1. Every terminal path (success, cancel, failure, timeout) must release resources exactly once:
   - socket/lock FD
   - freeze surface
   - child processes
   - GLib sources
   - temporary files (if any remain)
2. Calling `close()` multiple times is a no-op after the first.
3. Add `test_cleanup_is_idempotent`.

### Priority 6 — Delayed compositor events
1. Late presentation or grim completion after timeout/close must be ignored via the generation check.
2. Add a fault-injection matrix covering the cases in the review (Escape before screenshot, Print during closing, etc.).

### Architecture recommendation
Make the session controller the only place that decides state transitions. GTK signals, subprocess completions, and compositor notifications only report events to it.

### Suggested layout (once extracted)

```
capture-menu/
├── capture-menu.py          # thin entry point
├── capture/
│   ├── __init__.py
│   ├── controller.py
│   ├── session.py
│   ├── output.py
│   ├── freeze.py
│   ├── process.py
│   └── gtk_adapter.py
├── tests/
│   ├── conftest.py
│   ├── test_session_lifecycle.py
│   ├── test_stale_callbacks.py
│   ├── test_output_identity.py
│   ├── test_single_instance.py
│   ├── test_cleanup.py
│   └── integration/
└── PKGBUILD
```

Run fast unit tests with:
```bash
python -m pytest -q tests/ --ignore=tests/integration
```

## 4. Put the project in Git and upload to GitHub

1. On the user’s machine, create a clean directory:
   ```bash
   mkdir -p ~/src/capture-menu
   cp ~/.config/sway/scripts/capture-menu.py ~/src/capture-menu/
   # also copy any helper scripts, CSS, or config snippets you want versioned
   ```
2. Initialize and make the first commit (include the current script as-is).
3. Create the repository on GitHub (public or private as preferred) under the `unmellow` account. Suggested name: `sway-capture-menu` or `capture-menu`.
4. Push.
5. Add a short `README.md` describing the Print-key menu, freeze behaviour, and the keybinding snippet.

(The repository created alongside this file already contains the packaging skeleton and this instruction document. Replace the placeholder script with the real one from `~/.config/sway/scripts/capture-menu.py`.)

## 5. Arch package — PKGBUILD with explicit dependencies

Place this as `PKGBUILD` in the repository root (or in an AUR-ready package). All runtime dependencies are listed explicitly.

```bash
# Maintainer: ebny muskrat <...>
pkgname=sway-capture-menu
pkgver=0.1.0
pkgrel=1
pkgdesc="GTK layer-shell capture menu for Sway with freeze, area select, and GPU Screen Recorder integration"
arch=('any')
url="https://github.com/unmellow/sway-capture-menu"
license=('MIT')
depends=(
  'python'
  'python-gobject'
  'gtk3'
  'gtk-layer-shell'
  'grim'
  'slurp'
  'grimshot'          # from sway-contrib or AUR
  'wl-clipboard'
  'curl'
  'libnotify'
  'gpu-screen-recorder'   # provides gsr-cli / related tools
  # 'gpu-screen-recorder-ui'  # if gsr-ui-cli is required; uncomment if needed
)
optdepends=(
  'sway: for the Print keybinding and focused-output detection'
  'jq: optional helpers'
)
source=("capture-menu.py"
        "60-capture-keys.conf.example")
sha256sums=('SKIP' 'SKIP')   # replace with real sums after adding the script

package() {
  install -Dm755 capture-menu.py "$pkgdir/usr/bin/capture-menu"
  install -Dm644 60-capture-keys.conf.example \
    "$pkgdir/usr/share/doc/$pkgname/60-capture-keys.conf.example"
}
```

Notes:
- `grimshot` may need to be pulled from the `sway-contrib` package or AUR; list it explicitly.
- Confirm whether `gsr-ui-cli` comes from `gpu-screen-recorder` or `gpu-screen-recorder-ui` and adjust the depends line.
- After the real script is in the tree, run `updpkgsums` and rebuild.

## 6. Keybinding example (for the package docs)

```
# ~/.config/sway/config.d/60-capture-keys.conf
set $capture_menu capture-menu
bindsym Print exec $capture_menu || swaymsg mode "Capture"
```

## 7. Next actions for manager chan

1. Copy the real `capture-menu.py` into the new repository (replacing any placeholder).
2. Apply the six priority improvements above, starting with generation checks and single-instance ownership.
3. Add the minimal pytest suite described.
4. Push the repository and open it.
5. Build and test the PKGBUILD on the user’s Manjaro/Arch system (`makepkg -si`).
6. Once stable, consider submitting to the AUR.

The review-to-test workflow (YAML findings → invariant → test function) is recommended so future adversarial findings automatically produce regression tests.

---

*This file is ready to hand to manager chan. The accompanying GitHub repository contains the packaging skeleton so the project can be versioned immediately.*
