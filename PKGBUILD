# Maintainer: ebny muskrat <Amazingminecrafter2015@gmail.com>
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
  'grimshot'
  'wl-clipboard'
  'curl'
  'libnotify'
  'gpu-screen-recorder'
)
optdepends=(
  'sway: for the Print keybinding and focused-output detection'
  'gpu-screen-recorder-ui: if gsr-ui-cli is required'
)
source=("capture-menu.py"
        "60-capture-keys.conf.example")
sha256sums=('SKIP'
            'SKIP')

package() {
  install -Dm755 capture-menu.py "$pkgdir/usr/bin/capture-menu"
  install -Dm644 60-capture-keys.conf.example \
    "$pkgdir/usr/share/doc/$pkgname/60-capture-keys.conf.example"
}
