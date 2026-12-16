#!/bin/bash
#
# Build a real Marlin, configured like a CNC, as a host program talking
# G-code on stdin/stdout: the linux_native target of Marlin, with simulated
# steppers and endstops. For the integration tests of the MARLIN controller:
#
#   tests/host/build-marlin-sim.sh /tmp/marlin-sim
#   MARLIN_SIM="stdbuf -oL /tmp/marlin-sim/marlin" python -m unittest \
#       discover -s unittests/integration -p test_marlin.py -v
#
# Needs git, PlatformIO (pio) and a C++ compiler.

set -e

DIR=${1:?"Usage: $0 <build directory>"}
REPO=https://github.com/MarlinFirmware/Marlin.git
COMMIT=dcb50c01105451bd4815a154826f6a6764b77cf3  # bugfix-2.1.x, 2026-12-06

mkdir -p "$DIR"
cd "$DIR"
if [ ! -d src ]; then
	git init -q src
	git -C src remote add origin "$REPO"
fi
git -C src fetch -q --depth 1 origin "$COMMIT"
git -C src checkout -q --force FETCH_HEAD
cd src

# Race in the serial ring buffers of the simulator (threads): the index
# moves before the byte is written (or read), the other thread gets a byte
# not written yet ("0cho:busy" for "echo:busy"), or a lost "ok"
python3 - Marlin/src/HAL/LINUX/include/serial.h <<'EOF_PY'
import sys
p = sys.argv[1]
s = open(p).read()
s = s.replace(
    "    return buffer[mask(index_read++)];",
    "    const T value = buffer[mask(index_read)];\n"
    "    std::atomic_thread_fence(std::memory_order_seq_cst);\n"
    "    index_read = index_read + 1;\n"
    "    return value;")
s = s.replace(
    "    buffer[mask(index_write++)] = value;",
    "    buffer[mask(index_write)] = value;\n"
    "    std::atomic_thread_fence(std::memory_order_seq_cst);\n"
    "    index_write = index_write + 1;")
s = s.replace("#include <stdarg.h>", "#include <atomic>\n#include <stdarg.h>", 1)
assert s.count("atomic_thread_fence") == 2, "serial.h changed, check the patch"
open(p, "w").write(s)
EOF_PY

# The simulator never feeds the emergency parser (boards do it when a byte
# is received): M410, P000, R000... would only act when the line is read,
# P000/R000 not at all. Feed it in the thread receiving the bytes.
python3 - Marlin/src/HAL/LINUX/main.cpp <<'EOF_PY'
import sys
p = sys.argv[1]
s = open(p).read()
old = ("      for (std::size_t i = 0; i < strlen(buffer); i++)\n"
       "        usb_serial.receive_buffer.write(buffer[i]);")
assert s.count(old) == 1, "main.cpp changed, check the patch"
s = s.replace(old,
    "      for (std::size_t i = 0; i < strlen(buffer); i++) {\n"
    "        usb_serial.receive_buffer.write(buffer[i]);\n"
    "        TERN_(EMERGENCY_PARSER, emergency_parser.update(ep_state, buffer[i]));\n"
    "      }")
s = s.replace("void read_serial_thread() {",
    "#if ENABLED(EMERGENCY_PARSER)\n"
    "  static EmergencyParser::State ep_state = EmergencyParser::State::EP_RESET;\n"
    "#endif\n"
    "void read_serial_thread() {", 1)
open(p, "w").write(s)
EOF_PY

# A disabled timer interrupt still runs: the timer signal goes to any
# thread, sigprocmask() only blocks it in the calling one. So the steppers
# can't be suspended (P000 doesn't pause). Like an MCU, a tick of a disabled
# timer waits until it is enabled again: retried every 10 us meanwhile.
python3 - Marlin/src/HAL/LINUX/hardware/Timer.h <<'EOF_PY'
import sys
h = sys.argv[1]
s = open(h).read()
old = "    _this->start_time = Clock::nanos(); // wrap\n"
assert s.count(old) == 1, "Timer.h changed, check the patch"
s = s.replace(old, old +
    "    if (!_this->active) {\n"
    "      _this->setCompare(_this->frequency / 100000);\n"
    "      return;\n"
    "    }\n")
old = "  bool active;\n"
assert s.count(old) == 1, "Timer.h changed, check the patch"
s = s.replace(old, "  volatile bool active;\n")
open(h, "w").write(s)
EOF_PY

B=buildroot/bin
$B/opt_set MOTHERBOARD BOARD_SIMULATED
# What bCNC uses: stop and feed hold acting at once, probing, G54..G59
$B/opt_enable EMERGENCY_PARSER REALTIME_REPORTING_COMMANDS \
	FIX_MOUNTED_PROBE G38_PROBE_TARGET G38_PROBE_AWAY \
	CNC_COORDINATE_SYSTEMS SPINDLE_FEATURE
# The PWM check of the spindle does not build for the simulator
$B/opt_disable SPINDLE_LASER_USE_PWM
# The probe is the Z min endstop of the simulator
$B/opt_set NOZZLE_TO_PROBE_OFFSET "{ 0, 0, 0 }"
$B/opt_add NO_Z_SAFE_HOMING_WARNING
# The simulated axes ignore the inverted Y of the default config: Y would
# home away from its endstop
$B/opt_set INVERT_Y_DIR false
# Z of a CNC, not of a printer (5 mm/s), for fast tests
$B/opt_set DEFAULT_MAX_FEEDRATE "{ 300, 300, 30, 25 }" \
	DEFAULT_MAX_ACCELERATION "{ 3000, 3000, 1000, 10000 }" \
	HOMING_FEEDRATE_MM_M "{ (50*60), (50*60), (20*60) }" \
	Z_PROBE_FEEDRATE_FAST "(20*60)"

# Clean: a changed header (serial.h) is not always seen by the build
pio run -e linux_native -t clean >/dev/null
pio run -e linux_native -j"$(nproc)"
cp .pio/build/linux_native/program ../marlin
echo "Built $DIR/marlin"
