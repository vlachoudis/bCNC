#!/bin/bash
# Run hardware tests against the bCNC of this repository, see README.md
#   DEV=/dev/ttyUSB1 ./run.sh                  # the default set
#   DEV=/dev/ttyUSB2 ./run.sh t_basic t_abc     # chosen tests
#   DEV="/dev/ttyUSB1 /dev/ttyUSB3" ./run.sh    # split between 2 same boards
# env: DEV (required), CTL, OUT, TMO (seconds per test), FRESH, ONLY...
set -u
# A killed run.sh stops its test too: none left on the port
trap 'kill $(jobs -p) 2>/dev/null' EXIT; trap 'exit 1' INT TERM
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
TESTS=${*:-t_conn t_status t_inch t_stream t_hold t_purge t_ov t_spindle \
t_jog t_keys t_wcs t_probeunits t_probe t_alarm t_tool t_toolhal t_misc t_buf}
STAMP=${STAMP:-$(date +%Y%m%d-%H%M%S)}
set -- ${DEV:-}
if [ $# -gt 1 ]; then  # one run.sh a board, each takes the next test free
  export STAMP CLAIM=$(mktemp -d)
  for d; do DEV=$d "$0" $TESTS & done
  wait; rm -rf "$CLAIM"; exit
fi
[ -e "${DEV:-}" ] || { echo "DEV=${DEV:-} is not a port"; exit 1; }
export DEV OUT=${OUT:-$HERE/logs/$STAMP-${DEV##*/}} TMO=${TMO:-450}
export PYTHONPATH=$REPO/bCNC:$REPO   # not a bCNC installed in the system
export HOME=$(mktemp -d)             # a clean bCNC config, not ~/.config/bCNC
export LANGUAGE=en                   # the tests compare English messages
mkdir -p "$HOME/.config/bCNC"
printf '[bCNC]\ncheckinterval = 0\nlastcheck = 1999999999\n' > "$HOME/.config/bCNC/bCNC.ini"
mkdir -p "$OUT"
# All the tests in one bCNC (FRESH=1: one bCNC a test). When bCNC ends
# (watchdog), a new one runs the tests not started.
bcnc() {
  timeout $((TMO * $# + 60)) python "$HERE/harness.py" "$@" >> "$OUT/harness.out" 2>&1 &
  wait $!
}
todo=""; for t in $TESTS; do todo="$todo $HERE/${t%.py}.py"; done
while [ -n "$todo" ]; do
  if [ -n "${FRESH:-}" ]; then for f in $todo; do bcnc $f; done; else bcnc $todo; fi
  rest=""
  for f in $todo; do
    t=$(basename "$f" .py)
    [ -e "$OUT/$t.out" ] || [ -d "${CLAIM:-/nonexistent}/$t" ] || rest="$rest $f"
  done
  [ "$rest" = "$todo" ] && break  # none started
  todo=$rest
done
{ echo "DEV=$DEV CTL=${CTL:-GRBL1} bCNC $(git -C "$REPO" describe --always --dirty)"; } > "$OUT/summary.txt"
for t in $TESTS; do
  t=${t%.py}
  [ -e "$OUT/$t.out" ] || continue
  echo "### $t $(sed -n 's/^TIME //p' "$OUT/$t.out") s" >> "$OUT/summary.txt"
  sed -n '/RESULTS/,$p' "$OUT/$t.out" | grep "^PASS\|^FAIL" >> "$OUT/summary.txt"
  grep -q Traceback "$OUT/$t.out" && echo "TRACEBACK in $t" >> "$OUT/summary.txt"
  grep "^TIMEOUT\|^TMO" "$OUT/$t.out" >> "$OUT/summary.txt"
  grep -q "^Timeout (" "$OUT/$t.out" && echo "WATCHDOG in $t: bCNC stuck" >> "$OUT/summary.txt"
  grep -q "^TIME " "$OUT/$t.out" || echo "UNFINISHED $t" >> "$OUT/summary.txt"
done
echo "$DEV: $(grep -c "^PASS" "$OUT/summary.txt") PASS, $((SECONDS / 60)) min"
grep "^FAIL\|^TRACEBACK\|^TMO\|^WATCHDOG\|^UNFINISHED" "$OUT/summary.txt"
echo "logs: $OUT"
