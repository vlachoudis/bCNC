# Controller API plan

Baseline: `ca98db65` (branch `sender-rewrite`, after SENDERPLAN.md).
Temporary file, removed before the merge like SENDERPLAN.md.

## Goal

A plugin in `bCNC/controllers/` is a **translator** between bCNC and one
controller protocol, nothing else:

- received lines -> reports to the Sender (a few documented methods),
- actions of bCNC (jog, home, hold, WCS...) -> lines or bytes to send.

It does not touch flags of the Sender, the GUI, the job or the executor, and
the Sender does not know protocol details. Then a new controller (FluidNC,
Klipper, LinuxCNC...) is a new plugin, not changes all over bCNC.

Success criteria:
- **LoC**: non-test code lines of `bCNC/` go down at every step (measured,
  in the commit message).
- Each duplicated piece of logic exists once (greppable):
  - `sio_wait`, `runningPrev`, `controllerStateChange`, `_toolChange`,
    `_stop`, `abort()`, `errline`/`errcode`, `_alarm` are not written in
    `controllers/`;
  - no `event_generate`, `acceptKey` in `controllers/`;
  - no `cline` anywhere (the bytes pending are the lengths of `sline`).
- The plugin API is described once, at the top of `_GenericController.py`.
- All CI suites pass; the integration tests pass against the grblHAL
  simulator (`GRBL_SIM`) and the Marlin simulator (`MARLIN_SIM`).
- Hardware (GRBL 1.1h Arduino, grblHAL ESP32) rerun later with
  `tests/hardware/run.sh`.

## The API

Plugin -> Sender (serial thread), the only things a plugin calls:

| Call | For |
| :-- | :-- |
| `master.status(state)` | each status report, after the plugin wrote the position etc. to `CNC.vars`: state change, end of a job, tool change, the wait of `%wait` |
| `master.ack()` | the ok of the oldest line sent: removes it from `sline`, returns it |
| `master.error(line, failed, alarm)` | `error:`/`ALARM` (`failed`: the line it answers, or None) |
| `master.controllerReset()` | the controller (re)started: lines sent are lost |
| `master.probed(x, y, z)` | probe point, machine coordinates |
| `master.cycleStart()` | cycle start button of the machine |
| `master.serial_write(bytes)` | realtime bytes |
| `master.sendInternal(line, tag)` | a line of the plugin (query, M400), its ok not a line of the program |
| `master.sendGCode(line)` | a line as if the user typed it |
| `master.log.put(...)`, `_posUpdate`, `_gUpdate`, `_probeUpdate` | terminal, GUI refresh |

Read only: `master.sline`, `master.running`, `master.sio_wait`,
`master._toolChange`.

Sender -> plugin: `openSerial(device, baudrate)`, `parseLine(line)`,
`initController()`, `allDone(state)`, `consoleCommands`,
`toolChangeStart()`, `splitLine()`, `blocksReceive()`, `rx_buffer_size`,
`gcode_case`, `has_override`, and the actions of the GUI (`jog`, `home`,
`unlock`, `feedHold`, `resume`, `softReset`, `wcsCommand`, `setTLO`,
`view*`, `overrideSet`, `purgeController`...).

## Steps

Each step: tests green (CI suites + `GRBL_SIM` + `MARLIN_SIM`), LoC
measured, one commit.

1. **Reports** (done): `status()`, `ack()`, `error()`, `controllerReset()`
   in the Sender, plugins call them. `cline` removed (`parseLine(line)`,
   sline is `master.sline`). The wait of `%wait` decided once
   (`allDone(state)`, Marlin overrides: its M400). `_toolChange` derived by
   the Sender from the state `Tool` (any controller can report it),
   `pause()` in the Sender. Smoothie and GRBL 0.9 get the end of the job.
2. **Probe and brackets** (done): `probed()` once; the `[PRB:]`, `[TLO:]`,
   `[G..]` parsing of GRBL 0.9 and Smoothie (identical) in
   `_GenericController`.
3. **GUI out of plugins** (done): the key check of `!`/`~` in bmain;
   `wcsCommand()` returns the line, `Sender.wcsSet()` sends it and shows
   the status; feed hold, resume, home, unlock, resets: the plugin sends,
   the Sender keeps its flags; `__init__` and class attributes in the base.
4. **Cycle start pin** (done): `master.cycleStart()` decides (Idle, nothing
   runs), once per press, no print on every status report.
5. **Purge** (done, partly): `purgeController()` of the plugin stops the
   controller and returns the lines to send after (modes forgotten by the
   reset, `$X`); the Sender ends the run, stops the probe, sends them. `$X`
   is no longer lost on Stop. **Not done**: the GRBL and g2core purge still
   sleep on the GUI thread (1-12 s). As a program of the executor the reset
   banner aborts the purge itself (`controllerReset()` -> `abort()`), and
   errors of the lines still buffered restart it; it needs the reset to be
   known as expected first.
6. **Transport** (done): `openSerial(device, baudrate)` in the plugin
   (default pyserial `serial_for_url` + DTR reset of an Arduino): a plugin
   for a websocket or a python API (LinuxCNC) returns its own object.
7. **Console commands as data** (done): `consoleCommands` (Smoothie) instead
   of `executeCommand()`; an unknown command is refused by `check()`
   before a program starts, not when reached.

Not in this plan: the `grbl*` names of GUI actions, the legacy wrappers of
the Sender (GUI facade), `CNC.vars` names.

## Notes (from the sender rewrite)

- `G2Core.parseValues` set `master._update = True`, which did nothing;
  removed with `_update`.
- grblHAL ignores M6 of the current tool (no Tool state). The ESP32 grblHAL
  at hand hangs as soon as `$341=1` is set.
- `MARLIN.purgeController` and `RepRapFW.purgeController` read
  `master.running` to choose what to do: allowed (read only).
- Left in plugins: `master._msg` (GRBL1 tool change messages),
  `master._reset` (soft reset), `master.log`.
- Integration tests against the simulators: the grblHAL simulator fails
  `test_eeprom_write_waits_for_ok`, `test_jog`, `test_run_pause_resume`,
  `test_stop_and_run_again` also at `ca98db65` (simulator timing); the
  Marlin simulator sometimes hangs in G28 and fails
  `test_position_does_not_jump_back_while_streaming`, also at `ca98db65`.
- Marlin: the purge at the end of a job (jobDone) sends M410, which drops
  the moves planned in the next second: a program started right after
  the end of the previous one can lose its first moves (`test_probe` on
  the Marlin simulator fails sometimes). Older than this plan; the end of
  a job needs no M410.
