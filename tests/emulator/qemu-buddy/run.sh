#!/bin/bash
#
# Run the MK4 built by tests/emulator/qemu-buddy/build.sh in Mini404. The
# USB serial of the printer is on socket://127.0.0.1:<port> (default 5555),
# ready ~40 s after the start. Screenshot of the display, from the QMP
# socket:
#   echo '{"execute":"qmp_capabilities"}{"execute":"screendump",
#     "arguments":{"filename":"/tmp/s.ppm"}}' | socat - unix:<dir>/run/qmp.sock
#
# The emulator: no homing (G28 fails in the precise homing, set the
# position with G92), the moves run at about the real speed. M114 "Count"
# tells the steppers moved, not only the position planned.
# The EEPROM and xflash keep their content between the runs.

set -e

DIR=${1:?"Usage: $0 <build directory> [port]"}
PORT=${2:-5555}
DIR=$(cd "$DIR" && pwd)
cd "$DIR/run"

# cdc_baud: the baud rate the emulated host sets, 57600 switches the port
# of Buddy to its log instead of Marlin
LD_LIBRARY_PATH=$DIR/lib exec "$DIR/Mini404-dev-linux/qemu-system-buddy" \
	-machine prusa-mk4-027c -kernel firmware \
	-global STM32F4xx-usb.disable_sof_interrupt=true \
	-global STM32F4xx-usb.cdc_baud=115200 -icount 2 -display none \
	-drive id=usbstick,format=raw,file=fat:rw:usb \
	-device usb-storage,drive=usbstick \
	-drive id=mini404-eeprom,format=raw,file=eeprom.bin \
	-drive id=mini404-eeprom-sys,format=raw,file=eeprom_sys.bin \
	-drive id=mini404-xflash,format=raw,file=xflash.bin \
	-chardev socket,id=stm32usbfscdc,host=127.0.0.1,port=$PORT,server=on,wait=off \
	-monitor none -serial none \
	-qmp unix:qmp.sock,server=on,wait=off
