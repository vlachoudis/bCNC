# Tests on real controllers

These scripts drive the real bCNC GUI (`harness.py` starts bCNC from this
repository and runs the tests inside its Tk main loop) against a controller on
a serial port. They check what the user sees: DRO, states, alarms and errors,
and what goes over the wire. They complement the simulator tests in
`unittests/integration`, which cannot show firmware quirks.

The boards have no motors, switches or probe attached, so homing fails
(ALARM:9), probes find no contact (ALARM:5), and the probe and limit inputs
are never triggered. Do not run the tests on a real machine: they move all the
axes hundreds of mm and change settings.

## Running

```sh
DEV=/dev/ttyUSB1 tests/hardware/run.sh              # default set, about 15 min
DEV=/dev/ttyUSB2 tests/hardware/run.sh t_basic t_abc
DEV="/dev/ttyUSB1 /dev/ttyUSB3" tests/hardware/run.sh   # 2 same boards
```

Several boards test at the same time: one `run.sh` per board, each in its own
terminal (the logs go to `logs/<date>-<port>/`). Boards with the same firmware
and settings can share a run: `DEV` lists their ports, each board takes the
next test not taken yet.

- `DEV` (required): the serial port of the controller, or several.
- `CTL`: the bCNC controller plugin to use. The default is `GRBL1`; use
  `GRBL0` for Grbl 0.9.
- `TMO`: a time limit per test, in seconds (450): the test is stopped, the
  next one runs.
- `FRESH=1`: start bCNC for each test. By default all the tests run in one
  bCNC, connected once; before each test bCNC is put back as after the
  connect (its `CNC.vars`, a new file, a soft reset of the controller).
- `ONLY`: run only the named checks, for the tests that support it.
- `MODES`: the `$10` values `t_status` tests (`0,1,2,3`). grblHAL needs
  `480,481,482,483`: its `$10` is a bitmask, the WCO and Ov reports too.

Dialogs of bCNC are not shown: their text goes to the `.wire` log
(`DIALOG`) and to `T.dialogs`, so a test never waits for a click. Another
window (a crash report, Check for updates...) is closed at once and FAILs the
check `no unexpected dialog` with its text. A wait running to its limit is
logged (`TIMEOUT` and the line of the test). A main loop stuck for `WATCHDOG`
seconds (60) ends bCNC with the traceback of every thread in the `.out` of the
test; `run.sh` then starts bCNC again for the tests left. `summary.txt` gives
the seconds each test took.

`run.sh` uses the bCNC of this repository, not a system install. It also uses
a temporary `$HOME`, so it never touches your `~/.config/bCNC`.

Each run writes `logs/<date>/`, which git ignores:
- `summary.txt`: the PASS and FAIL lines of every test.
- `<test>.out`: the test's own output.
- `<test>.py.wire`: every byte sent and received, with timestamps.

Before testing, save the controller's settings (`$$`, `$#`, `$N`) and restore
them afterwards. The tests change `$10`, `$13`, `$22`, the work offsets and
the startup blocks, and the soft limits. The harness puts the `$$` settings
back as they were before the first test (`logs/.../settings.txt`) before each
test and at the end, also after a test stopped by `TMO`; not the work offsets
and the startup blocks.

With no motors, the boards move as fast as their step rate allows, which
shortens the runs: 100 steps/mm (`$100`-`$102`), a maximum rate of 15000
mm/min (`$110`-`$112`, 25 kHz, a Nano does about 30 kHz) and an acceleration
of 5000 mm/s² (`$120`-`$122`). The positions the tests check are multiples of
0.01 mm.

To check the harness itself without a board, connect it to the simulator
`tests/fake/fake-grbl.py` through a pseudo terminal:

```sh
socat PTY,link=/tmp/fakegrbl,raw,echo=0 EXEC:"python tests/fake/fake-grbl.py" &
DEV=/tmp/fakegrbl tests/hardware/run.sh t_basic t_purge
```

The simulator does not report the TLO, so the TLO checks of `t_purge` fail.

## Agentic run

We want to be very efficient with token/credit use. Maybe first run some basic tests
on most common controller, fix the bugs and then add less common controllers.
So we don't have to repeat same mistakes burning tokens in parallel on the same bugs.

When running the tests, it is important to use cheap AI models for execution and data acquiry.
While keeping the current main model only for final analysis of reports and implementing fixes.

It is also reasonable to spin one (cheap model) subagent per each piece of hardware available,
so tests can run in parallel on multiple hardware controllers.

We also want to be efficient with total test run time. Make sure tests are not timeouting
waiting for user input in GUI code, modal window, popup, entry or anything like that.
Time how long individual tests took and when doing the final analysis, check that
none of the tests took unreasonable amount of time for given test case.

## Tests

Each test file defines `tests(T)`, a generator that yields the seconds to
wait. `T` gives it helpers: `send`, `idle`, `settle`, `wait`, `runfile`,
`check`, `wpos`/`mpos(n)` and `errs`. See `harness.py`.

| Test | What it covers |
|---|---|
| t_basic | Connect and one move |
| t_conn | Controller autoselect, hard and soft reset, ALARM:3 and unlock, close and reopen |
| t_status | DRO with `$10`=0..3, G54/G55, G92 and TLO, also while running |
| t_inch | Jog, go to and set WPOS with `$13`=0/1 and bCNC in mm or inch (#1812) |
| t_stream | A 400-line job with arcs, check mode, an error stops the job (error line, rerun), EEPROM writes and long lines in a job |
| t_hold | Pause and resume, Start during a hold, Stop (modes restored, no alarm, also while decelerating) |
| t_purge | G92 and TLO kept after a job ends (the reset clears them) |
| t_ov | Feed, rapid and spindle overrides set from the GUI, idle and while running, the values reported |
| t_spindle | Spindle buttons, M3/M4/M5 in a job, laser mode |
| t_jog | Jog buttons and steps, jog while the controller is in G20, jog refused while running, soft limits (ALARM:2, error:15) |
| t_keys | Arrow key held down: stops within 1 s of release (#1458) |
| t_wcs | Zero and set WPOS buttons, WCS buttons, go to origin, Move to, TLO, all with a G20 startup block (#1812) |
| t_probeunits | Probe command in bCNC's units, travel and feed (#1812) |
| t_probe | G38.2 and G38.3 without contact, probe already triggered, probe center failure |
| t_alarm | Homing lock at connect, `$H` without switches (ALARM:9), `$X` |
| t_tool | M6 with tool policies 0 to 4 (`POL=0,1` limits the policies tested) |
| t_toolhal | grblHAL manual tool change (`$341=1`): a job and a macro wait in the Tool state, jog, touch off, cycle start; Stop. Skipped on other firmware |
| t_misc | Job started in ALARM, M0/M1/M30, short programs, close during a job and reconnect, an error in check mode |
| t_buf | Lines longer than the 128-byte receive buffer |
| t_abc | 6 axes: A/B/C DRO, buttons, jog keys, G92, a job. Not in the default set |

A FAIL is not always a bCNC bug. Compare it with the expected differences
below and with the last results, then read the `.wire` log.

## Tested so far

Results of tests should update supported controller table in the main repository README,
so users can get brief overview of the tested hardware without unnecessary clutter of details.
This table is only to optionaly track internal details about testing, what is left to re-test,
etc... maybe we can remove this table completely later.

The last runs were made on 2026-12-21 with bCNC 3bc7375b (v1.0.4), the
default set (with `t_abc` on 6 axes): GRBL 1.1h 219 checks, 1 FAIL; grblHAL
228 checks, 17 FAIL (6 axes: 239, 18 FAIL); Grbl_Esp32 230, 10 FAIL; FluidNC
230, 42 FAIL; Grbl 0.9j 222, 58 FAIL. Marlin: `t_basic` and `MarlinTest` of
`test_marlin` (`MARLIN_PORT`) pass. The FAILs: below. µCNC, RabbitGRBL and
MKS were tested on 2026-12-15 with bCNC 15431eb5 (connect, stop, purge,
errors and alarms). The README table "Tested controllers" lists the
firmware quirks found.

| Board | Port here | Firmware | Notes |
|---|---|---|---|
| Arduino Nano | ttyUSB0 | GRBL 1.1h | Stock firmware; settings in `tests/firmware/nano-grbl11h-settings.txt`. The default set of this harness passes, but the known jog cancel below |
| Arduino Mega | ttyUSB2 | Grbl 0.9j | Built from the last 0.9 commit with `CPU_MAP_ATMEGA2560`; use `CTL=GRBL0` |
| Arduino Mega (RAMPS) | ttyUSB2 | µCNC 1.17.3 | 3 and 6 axes; reports itself as "Grbl 1.1f". Writing `$N0=` corrupts its EEPROM; a resume waits about 5 s |
| ESP32 | ttyUSB1 | grblHAL 1.1f | Prebuilt 3 axes; settings in `tests/firmware/esp32-grblhal-settings.txt`. 6 axes need `N_AXIS=6` added to the compile definitions in CMakeLists, plus A/B/C pins in the generic map |
| ESP32 | ttyUSB1 | Grbl_Esp32 1.3a | 6 axes with `test_drive6.h`, radio off; no `Bf:` report |
| ESP32 | ttyUSB1 | FluidNC 4.1.1 | 6 axes, `tests/firmware/fluidnc-6axis.yaml`, WiFi off; reports Ov and WCO late (1 to 4 s) |
| ESP32 | ttyUSB1 | RabbitGRBL 1.6.2 | 4 axes. Builds only with the Arduino ESP32 core 2.0.0 and a missing include added; its version is not detected |
| ESP32 | ttyUSB1 | MKS DLC32 V2.1.0 | The full image of MKS, radio off |
| ESP32 | ttyUSB1 | µCNC 1.17.3 | Wemos D1 R32 map, built with `DISABLE_ALL_CONTROLS DISABLE_ALL_LIMITS` (floating inputs); partly tested |
| Arduino Mega | ttyUSB2 | Marlin bugfix-2.1.x | `tests/firmware/build-marlin-mega.sh`; the harness is for Grbl, only `t_basic` applies |

The Mega and ESP32 results in `results/` come from earlier harnesses that are
not kept here. Their checks match the tests above (`t_abc` comes from the
ESP32 one). Expected differences from GRBL 1.1h:

- Grbl 0.9j: no realtime overrides and no `$J` jog cancel. The work position
  comes from `$#`, so the DRO while running a program that changes G10 is
  stale until the job ends. Its alarms are text (`ALARM: Soft limit`) and
  its report has no FS, so the checks of the overrides, the spindle, the
  soft limits, the probe and the alarms FAIL; also `pause button holds`
  (Hold is reported while it still decelerates), `eeprom lines mid
  program` (`error: Not idle`), `check mode error stops, stays in check`
  and `controller still G20 after jog`.
- grblHAL: soft limits are enforced only after homing. G38.3 to the current
  position is error:33. `$N` in a job is error:8 (not Idle). It does not
  lock after a soft reset, only after a power-up.
- grblHAL with 6 axes: no spindle direction (M4 is error:20).
- Grbl_Esp32: `$23=3` (homing to minus), the soft limit checks expect the
  plus side.
- FluidNC: WCO and Ov are reported late, so the DRO checks of `t_status`,
  `t_wcs`, `t_inch` and `t_ov` FAIL. The soft limits are off in
  `fluidnc-6axis.yaml`, `$N` is error:3, `$H` without switches error:5.
- The probe input of the bare ESP32 boards floats triggered: set `$6=1`.
- The 6-axis checks fail on a firmware built with 3 axes.

Known bCNC bug, not fixed: `t_jog` "line after a jog cancel" FAILs on GRBL
1.1, grblHAL, Grbl_Esp32 and FluidNC. A line sent right after a jog cancel (a jog key released) is
refused by GRBL 1.1 (error:9 or error:8); grblHAL drops a `$J` it did not
read yet, its ok never comes and the next lines wait for it.

Not tested, because there is no hardware: Smoothieware, g2core and
RepRapFirmware.
