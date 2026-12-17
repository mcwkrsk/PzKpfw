#!/bin/bash
# Install the built package in a clean Arch container and smoke-test it:
# pacman -U must accept the file, the launcher must exist and the installed
# copy must load the Qt interface exactly like the Windows install does.
set -eu

pacman -Sy --noconfirm python pyside6 python-docx python-pillow tk hicolor-icon-theme
pacman -U --noconfirm /work/packaging/arch/work/pzkpfw-*.pkg.tar.zst
pacman -Qip /work/packaging/arch/work/pzkpfw-*.pkg.tar.zst | sed -n '1,14p'
command -v pzkpfw
ls -l /usr/bin/pzkpfw /usr/sbin/pzkpfw 2>&1 || true
test -r /opt/pzkpfw/pzkpfw.pyw
test -f /usr/share/applications/pzkpfw.desktop
test -f /usr/share/mime/packages/pzkpfw.xml
test -f /usr/share/icons/hicolor/256x256/apps/pzkpfw.png

QT_QPA_PLATFORM=offscreen python3 - <<'EOF'
import os
import sys

sys.path.insert(0, "/opt/pzkpfw/app")
os.environ["PZKPFW_INSTALL_DIR"] = "/opt/pzkpfw"
from is2_re import installation
from is2_re.qtui import main_window  # noqa: F401  (imports the whole Qt stack)

assert installation.is_installed_copy(), "marker file not recognised"
print("installed copy OK: Qt interface imports, marker recognised")
EOF