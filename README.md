# sway-capture-menu

GTK3 + gtk-layer-shell capture menu for Sway.

Press Print to freeze the focused output and show a menu for:

- Full-screen or area screenshots (grim + slurp)
- Upload / copy
- Recording and instant replay via GPU Screen Recorder (`gsr-ui-cli`)

A small resident helper keeps subsequent launches fast.

## Installation (Arch)

See `PKGBUILD`. Runtime dependencies are listed explicitly.

## Keybinding

```
# ~/.config/sway/config.d/60-capture-keys.conf
set $capture_menu /usr/bin/capture-menu
bindsym Print exec $capture_menu || swaymsg mode "Capture"
```

## Development

The project is being refactored toward a testable session controller with generation-based stale-callback protection. `capture-menu-improvements.md` holds the historical planning notes from that review; Priorities 1–6 are implemented, and some of its earlier proposals were superseded (see the banner at its top).

## License

MIT

## Behaviour

- **Print** opens the menu. **A second Print while the menu is open closes it** (it does not focus or stack another menu). Escape and clicking outside also close it.
- A small resident helper (`capture-menu.py --daemon`) stays running after the first use so later presses are fast. Only one helper runs at a time: it holds an exclusive lock on `$XDG_RUNTIME_DIR/capture-menu.lock` for its whole lifetime (released automatically if it exits or crashes). A second helper sees the lock and exits. After taking the lock, the helper also checks whether an older helper (from a version without the lock) answers on the socket; that check is a best-effort migration compatibility measure, not the ownership mechanism.

## Tests

Headless; they never open a window and use a private runtime directory, so the live helper is not touched.

    python -m pytest -q tests
