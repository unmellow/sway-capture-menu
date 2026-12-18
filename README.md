# sway-capture-menu

GTK3 + gtk-layer-shell capture menu for Sway.

Press Print to freeze the focused output and show a menu for:

- Full-screen or area screenshots (grim + slurp)
- Upload / copy
- Recording and instant replay via GPU Screen Recorder (`gsr-ui-cli`)

A small resident helper keeps subsequent launches fast.

## Installation (Arch / Manjaro)

See `PKGBUILD`. Runtime dependencies are listed explicitly.

## Keybinding

```
# ~/.config/sway/config.d/60-capture-keys.conf
set $capture_menu capture-menu
bindsym Print exec $capture_menu || swaymsg mode "Capture"
```

## Development

The project is being refactored toward a testable session controller with generation-based stale-callback protection. See `capture-menu-improvements.md` for the full instruction list derived from the adversarial review.

## License

MIT
