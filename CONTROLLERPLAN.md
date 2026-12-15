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
| `master.error(line, failed)` | `error:`/`ALARM` (`failed`: the line it answers, or None) |
| `master.controllerReset()` | the controller (re)started: lines sent are lost |
| `master.probed(x, y, z)` | probe point, machine coordinates |
| `master.cycleStart()` | cycle start button of the machine |
| `master.serial_write(bytes)` | realtime bytes |
| `master.sendInternal(line, tag)` | a line of the plugin (query, M400), its ok not a line of the program |
| `master.sendGCode(line)` | a line as if the user typed it |
| `master.log.put(...)`, `_posUpdate`, `_gUpdate`, `_probeUpdate` | terminal, GUI refresh |

Read only: `master.sline`, `master.running`, `master.sio_wait`,
`master._toolChange`, `master.gcode.probe`.

Sender -> plugin: `parseLine(line)`, `initController()`, `allDone(state)`,
`toolChangeStart()`, `splitLine()`, `blocksReceive()`, `rx_buffer_size`,
`gcode_case`, `has_override`, and the actions of the GUI (`jog`, `home`,
`unlock`, `feedHold`, `resume`, `softReset`, `wcsCommand`, `setTLO`,
`view*`, `overrideSet`, `purgeController`...).

## Steps

Each step: tests green (CI suites + `GRBL_SIM` + `MARLIN_SIM`), LoC
measured, one commit.

1. **Reports**: `status()`, `ack()`, `error()`, `controllerReset()` in the
   Sender, plugins call them. `cline` removed (`parseLine(line)`, sline is
   `master.sline`). The wait of `%wait` decided once (`allDone(state)`,
   Marlin overrides: its M400). `_toolChange` derived by the Sender from
   the state `Tool` (any controller can report it), `pause()` in the Sender.
   Smoothie gets the end of the job (it never called the state change).
2. **Probe and brackets**: `probed()` once; the `[PRB:]`, `[TLO:]`, `[G..]`
   parsing of GRBL 0.9 and Smoothie (identical) in `_GenericController`.
3. **GUI out of plugins**: the key check of `!`/`~` in bmain, not in four
   plugins; `wcsCommand()` returns the line, the Sender sends it and shows
   the status (three copies of `_wcsSet`); `__init__` and class attributes
   (`gcode_case`, `has_override`) in the base class.
4. **Cycle start pin**: `master.cycleStart()` decides (Idle, nothing runs),
   once per press, no print on every status report.
5. **Purge without sleeping on the GUI thread**: the steps of the purge
   (hold, wait for the motion to stop, reset, wait for the banner, restore
   modes) as a program of callables of the executor, `$X` no longer lost.
6. **Transport**: `openSerial(device, baudrate)` in the plugin (default
   pyserial `serial_for_url` + DTR reset of an Arduino): a plugin for a
   websocket or a python API (LinuxCNC) brings its own.
7. **Console commands as data**: `executeCommand()` -> a tuple of command
   words of the controller (Smoothie), sent as raw lines, known to
   `check()` before a program runs.

Not in this plan: the `grbl*` names of GUI actions, the legacy wrappers of
the Sender (GUI facade), `CNC.vars` names.

## Notes (from the sender rewrite)

- `G2Core.parseValues` set `master._update = True`, which did nothing;
  removed with `_update`.
- grblHAL ignores M6 of the current tool (no Tool state). The ESP32 grblHAL
  at hand hangs as soon as `$341=1` is set.
- `MARLIN.purgeController` and `RepRapFW.purgeController` read
  `master.running` to choose what to do: allowed (read only).
