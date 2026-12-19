# Maintainer: ebny muskrat <Amazingminecrafter2015@gmail.com>
pkgname=sway-capture-menu
pkgver=0.2.0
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
  'wl-clipboard'
  'curl'
  'libnotify'
  'gpu-screen-recorder-ui'
  'swappy'
  'sway'
)
source=("capture-menu.py"
        "60-capture-keys.conf.example")
sha256sums=('fc4d08f717de563bc74c39aba9c688d9751ddc25fb155a6308ce0af528df7384'
            '5e541efa8db50c4579c2172aaadd99e18358db4f307af8cc275800084cdafae4')

package() {
  install -Dm755 capture-menu.py "$pkgdir/usr/bin/capture-menu"
  install -Dm644 60-capture-keys.conf.example \
    "$pkgdir/usr/share/doc/$pkgname/60-capture-keys.conf.example"
}
