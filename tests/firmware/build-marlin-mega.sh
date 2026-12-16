#!/bin/bash
#
# Build Marlin for a bare Arduino Mega 2560 (RAMPS pinout, nothing
# connected) and flash it, for the integration tests of the MARLIN
# controller on real hardware:
#
#   tests/firmware/build-marlin-mega.sh /tmp/marlin-mega /dev/ttyUSB0 [plain]
#   MARLIN_PORT=/dev/ttyUSB0 python -m unittest \
#       discover -s unittests/integration -p test_marlin.py -k MarlinTest -v
#
# "plain" builds Marlin without the emergency parser, the realtime commands
# and the position report (stop and feed hold as on most printers).
#
# Nothing is connected, so: a dummy thermistor (25 C) and no bed, the
# endstops read hit (pullup), homing ends at once. The probe is pin 32 (AUX),
# not hit; "M42 P32 I1 S0" makes it hit (the pin, an output low, reads low).
# Overwrites the flash of the board: save it first, e.g.
#   avrdude -p m2560 -c wiring -P /dev/ttyUSB0 -b 115200 -U flash:r:mega.hex:i
#
# Needs git, PlatformIO (pio) and avrdude. MARLIN_GIT: another Marlin clone
# (not MARLIN_REPO: the config scripts of Marlin read it).

set -e

DIR=${1:?"Usage: $0 <build directory> <port> [plain]"}
PORT=${2:?"Usage: $0 <build directory> <port> [plain]"}
VARIANT=${3:-cnc}
REPO=${MARLIN_GIT:-https://github.com/MarlinFirmware/Marlin.git}
COMMIT=dcb50c01105451bd4815a154826f6a6764b77cf3  # bugfix-2.1.x, 2026-12-06

mkdir -p "$DIR"
cd "$DIR"
[ -d src ] || git init -q src
git -C src remote remove origin 2>/dev/null || true
git -C src remote add origin "$REPO"
git -C src fetch -q --depth 1 origin "$COMMIT"
git -C src checkout -q --force FETCH_HEAD
cd src

B=buildroot/bin
# The port at the speed bCNC uses
$B/opt_set BAUDRATE 115200
# No thermistor
$B/opt_set TEMP_SENSOR_0 998 TEMP_SENSOR_BED 0
# Z homes up, to Z max: the Z min endstop, always hit, would stop G38
$B/opt_set Z_HOME_DIR 1 Z_MAX_POS 20
# Z of a CNC, not of a printer (5 mm/s), for fast tests
$B/opt_set DEFAULT_MAX_FEEDRATE "{ 300, 300, 30, 25 }" \
	DEFAULT_MAX_ACCELERATION "{ 3000, 3000, 1000, 10000 }" \
	HOMING_FEEDRATE_MM_M "{ (50*60), (50*60), (20*60) }"
# The probe on its own pin (32), open = not hit; M42 sets it
$B/opt_disable Z_MIN_PROBE_USES_Z_MIN_ENDSTOP_PIN
$B/opt_set Z_MIN_PROBE_ENDSTOP_HIT_STATE LOW
$B/opt_enable FIX_MOUNTED_PROBE G38_PROBE_TARGET G38_PROBE_AWAY \
	DIRECT_PIN_CONTROL
$B/opt_set NOZZLE_TO_PROBE_OFFSET "{ 0, 0, 0 }"
$B/opt_add NO_Z_SAFE_HOMING_WARNING
if [ "$VARIANT" != plain ]; then
	# What bCNC uses: stop and feed hold acting at once, G54..G59, the
	# position while moving
	$B/opt_enable EMERGENCY_PARSER REALTIME_REPORTING_COMMANDS \
		CNC_COORDINATE_SYSTEMS SPINDLE_FEATURE \
		AUTO_REPORT_POSITION AUTO_REPORT_REAL_POSITION
fi

pio run -e mega2560
avrdude -p m2560 -c wiring -P "$PORT" -b 115200 -D \
	-U flash:w:.pio/build/mega2560/firmware.hex:i
echo "Flashed $PORT"
