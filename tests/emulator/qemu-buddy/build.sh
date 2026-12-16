#!/bin/bash
#
# Build Prusa-Firmware-Buddy for the MK4 and get the Mini404 emulator
# (QEMU of the Buddy boards), to test the MARLIN controller against a Prusa
# printer without one:
#
#   tests/emulator/qemu-buddy/build.sh /tmp/buddy-sim
#   tests/emulator/qemu-buddy/run.sh /tmp/buddy-sim &          # serial: port 5555
#   PYTHONPATH=$PWD/bCNC:$PWD python3 tests/emulator/qemu-buddy/check.py \
#       socket://127.0.0.1:5555 [nobuddy]
#
# The firmware is built without the bootloader. A small patch is needed:
# the hardware check is skipped, because the board of Mini404 does not read
# like an MK4 ("Wrong hardware" screen). Marlin is not changed.
#
# Mini404 "dev": the release (v0.9.10) Buddy uses for its own tests sends
# no data over the USB serial (the TinyUSB enumeration stalls). "dev" is a
# moving tag, the build tested is from 2026-11-29.
#
# Needs curl, python3 (with pillow, pyyaml, polib, ecdsa, click, numpy,
# requests installed; the pinned requirements.txt of Buddy do not install
# on new Python versions) and the libs of Mini404 (SDL2, GLEW, ...).
# Downloads ~1.5 GB (the toolchains), the build takes ~15 minutes.
# If github.com fails (TLS name mismatch on a broken IPv6 DNS), use
# CURL_OPTS=-4 and for the toolchains a sitecustomize.py forcing IPv4
# (socket.getaddrinfo with AF_INET) in PYTHONPATH.

set -e

DIR=${1:?"Usage: $0 <build directory>"}
VERSION=6.2.6
MINI404=https://github.com/vintagepc/MINI404/releases/download/dev/Mini404-dev-linux.tar.bz2

mkdir -p "$DIR"
DIR=$(cd "$DIR" && pwd)
cd "$DIR"
SRC=$DIR/Prusa-Firmware-Buddy-$VERSION

if [ ! -d "$SRC" ]; then
	curl $CURL_OPTS -fL -o buddy.tgz \
		https://github.com/prusa3d/Prusa-Firmware-Buddy/archive/refs/tags/v$VERSION.tar.gz
	tar xzf buddy.tgz
fi
if [ ! -d Mini404-dev-linux ]; then
	curl $CURL_OPTS -fL -o mini404.tbz "$MINI404"
	tar xjf mini404.tbz
fi
# Mini404 is linked to libGLEW 2.2: a newer one works
if ! ldconfig -p | grep -q libGLEW.so.2.2; then
	mkdir -p lib
	ln -sf "$(ldconfig -p | grep -o '/[^ ]*libGLEW.so.2.[0-9]*$' | head -1)" \
		lib/libGLEW.so.2.2
fi

cd "$SRC"
# The board of Mini404 does not pass the check of the MK4 hardware
grep -q "SIM: Mini404" src/hw/mk4_ix/hw_configuration.cpp ||
	sed -i 's/^bool Configuration::is_fw_incompatible_with_hw() {$/&\n    return false; \/\/ SIM: Mini404 does not read like an MK4/' \
		src/hw/mk4_ix/hw_configuration.cpp

# The python of the system and its packages, plus the few missing ones
if [ ! -d .venv ]; then
	python3 -m venv --system-site-packages .venv
	.venv/bin/python -m pip install -q qoi littlefs-python python-bidi
fi
# The toolchains (not utils/bootstrap.py: it installs requirements.txt)
(cd utils && ../.venv/bin/python -c "
import bootstrap as b
b.os.makedirs(b.dependencies_dir, exist_ok=True)
for d in b.dependencies:
    if not b.recommended_version_is_available(d):
        b.install_dependency(d)")

.venv/bin/python utils/build.py --preset mk4 --build-type release \
	--bootloader no --skip-bootstrap --final
FW=build/products/mk4_release_noboot_$VERSION

# The printer: EEPROM with the wizard and selftests done (or it does not
# get to the home screen), empty xflash, a USB stick with the firmware
# (the resources of the xflash are installed from it on the first boot)
cd "$DIR"
mkdir -p run/usb
cp "$SRC/$FW" run/firmware
cp "$SRC/$FW.bbf" run/usb/firmware.bbf
"$SRC/.venv/bin/python" - "$SRC/utils" <<'EOF_PY'
import struct, sys
sys.path.insert(0, sys.argv[1])
from persistent_stores import eeprom
no = struct.pack('<B', False)
items = {'Run Selftest': no, 'Run XYZ Calibration': no,
         'Run First Layer': no, 'FSensor Enabled': no,
         'Selftest Result Gears': 21 * b'\xaa'}
open("run/eeprom.bin", "wb").write(eeprom.generate_bank(
    sequence_id=1, version=1, items=list(items.items())))
open("run/eeprom_sys.bin", "wb").write(b'\xff' * 8192)
EOF_PY
truncate -s 8M run/xflash.bin
echo "Built in $DIR, run: tests/emulator/qemu-buddy/run.sh $DIR"
