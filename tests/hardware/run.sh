#!/bin/bash
# Run hardware tests against the bCNC of this repository, see README.md
#   DEV=/dev/ttyUSB1 ./run.sh                  # the default set
#   DEV=/dev/ttyUSB2 ./run.sh t_basic t_abc     # chosen tests
# env: DEV (required), CTL, OUT, TMO (seconds per test), ONLY...
set -u
# A killed run.sh stops its test too: none left on the port
trap 'kill $(jobs -p) 2>/dev/null' EXIT; trap 'exit 1' INT TERM
[ -e "${DEV:-}" ] || { echo "DEV=${DEV:-} is not a port"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
export DEV OUT=${OUT:-$HERE/logs/$(date +%Y%m%d-%H%M%S)}
export PYTHONPATH=$REPO/bCNC:$REPO   # not a bCNC installed in the system
export HOME=$(mktemp -d)             # a clean bCNC config, not ~/.config/bCNC
mkdir -p "$HOME/.config/bCNC"
printf '[bCNC]\ncheckinterval = 0\nlastcheck = 1999999999\n' > "$HOME/.config/bCNC/bCNC.ini"
mkdir -p "$OUT"
TESTS=${*:-t_conn t_status t_inch t_stream t_hold t_purge t_ov t_spindle \
t_jog t_keys t_wcs t_probeunits t_probe t_alarm t_tool t_toolhal t_misc t_buf}
{ echo "DEV=$DEV CTL=${CTL:-GRBL1} bCNC $(git -C "$REPO" describe --always --dirty)"; } > "$OUT/summary.txt"
for t in $TESTS; do
  t=${t%.py}
  timeout "${TMO:-450}" python "$HERE/harness.py" "$HERE/$t.py" > "$OUT/$t.out" 2>&1 &
  wait $!
  echo "### $t" >> "$OUT/summary.txt"
  sed -n '/RESULTS/,$p' "$OUT/$t.out" | grep "^PASS\|^FAIL" >> "$OUT/summary.txt"
  grep -q Traceback "$OUT/$t.out" && echo "TRACEBACK in $t" >> "$OUT/summary.txt"
done
grep -c "^PASS" "$OUT/summary.txt" | sed 's/^/PASS: /'
grep "^FAIL\|^TRACEBACK" "$OUT/summary.txt"
echo "logs: $OUT"
