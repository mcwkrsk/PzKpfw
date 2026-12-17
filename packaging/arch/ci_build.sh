#!/bin/bash
# Build pzkpfw-<ver>-<rel>-x86_64.pkg.tar.zst inside a clean Arch Linux
# container (used by Docker; on any Arch Linux the same is just `makepkg -cf`).
set -eu

# A working tree checked out on Windows may carry CRLF endings; makepkg and
# the launcher script must see LF.
sed -i 's/\r$//' /work/packaging/arch/PKGBUILD /work/packaging/arch/pzkpfw

# base-devel for makepkg plus the runtime dependencies: makepkg refuses to
# build while declared depends are missing from the build environment.
deps='base-devel pyside6 python-docx python-pillow tk hicolor-icon-theme'
if ! pacman -Sy --noconfirm $deps; then
  pacman-key --init
  pacman-key --populate archlinux
  pacman -Sy --noconfirm $deps
fi

useradd -m builder
work=/work/packaging/arch/work
mkdir -p "$work"
chown builder:builder "$work"
cp /work/packaging/arch/PKGBUILD /work/packaging/arch/pzkpfw \
   /work/packaging/arch/pzkpfw.desktop /work/packaging/arch/pzkpfw.xml \
   /work/packaging/arch/pzkpfw.png "$work/"
su builder -c "cd '$work' && makepkg -cf --noconfirm"
ls -l "$work"/*.pkg.tar.zst