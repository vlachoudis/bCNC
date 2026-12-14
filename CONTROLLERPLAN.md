# Controller API: notes for the cleanup after the sender rewrite

Collected while implementing SENDERPLAN.md (section 9). One bullet per
finding, with the file/method. Not fixed in the sender rewrite unless a step
needed it.

- `sio_wait` (`%wait`): each plugin repeats "Idle and nothing pending, clear
  `master.sio_wait`" in its own parser: `GRBL0.parseLine`,
  `GRBL1.parseBracketAngle`, `SMOOTHIE.parseBracketAngle`, `G2Core.parseLine`,
  `_GenericMarlin.ack` (M400 sent from `viewStatusReport`). The executor only
  needs one question, e.g. `mcontrol.allDone(cline)`, or a callback.
- `master.abort()` replaced `master._stop = True` in `_GenericController.parseLine`
  (error/ALARM and the reset banner), `_GenericMarlin.error`, `MARLIN.parseOther`.
  The error branch of `_GenericController.parseLine` and `_GenericMarlin.error`
  also write `CNC.vars["errline"/"errcode"]`, `master._alarm`,
  `master._posUpdate` themselves: one `master.controllerError(line, failed)`
  would hold that logic once.
- `master.runningPrev` / `controllerStateChange()` bookkeeping is repeated in
  `GRBL1.parseBracketAngle`, `G2Core`, `_GenericMarlin.setState`.
- Plugins query the controller with `master.sendGCode("$#")`, `"$G"`, `"$I"`
  (`_GenericController.viewParameters/viewState`, `SMOOTHIE`, ...): these go
  through `submit()` like lines of the user, and are refused while a job runs.
  A query is not a program line: `sendInternal()` (or a raw path) would fit.
  `Sender.controllerStateChange` now skips them while running.
- `purgeController()` of the plugins sleeps (`time.sleep(1)`, waits up to 10 s
  for the hold) on the GUI thread, and calls `master.runEnded()` and
  `master.stopProbe()` itself.
- `MARLIN.purgeController` reads `master.running` to choose a message.
- The reset banner (`_GenericController.parseLine` "Grbl ...", `MARLIN.parseOther`
  "start") still sets `master._stop = True` itself, next to `master.abort()`:
  the pump must drop its queue after a reset even with no program executing.
  One `master.controllerReset()` would say it.
- `master.running` means "a job runs"; plugins read it for their own
  decisions (`GRBL1.parseBracketAngle` cycle start pin,
  `_GenericMarlin.currentState`, `RepRapFW`, `MARLIN.purgeController`).
  Programs of the terminal/macros are not jobs, plugins can't see them.
- grblHAL tool change (SENDERPLAN step 5, done): the plugin acknowledges
  the Tool state itself (`GRBL1.toolChangeStart`), the executor waits after
  every line with M6 (`Sender.M6PAT`, jobs and macros), lines of the user
  go straight to the pump queue during the Tool state. Verified on the
  grblHAL simulator (the ESP32 grblHAL at hand hangs as soon as `$341=1` is
  set). `master._toolChange` is still a flag of the plugin read by the
  Sender (`_takeInbox`, pump), `_GenericController.pause/parseLine` and
  `bmain`. grblHAL ignores M6 of the current tool (no Tool state).
- `GRBL1.parseBracketAngle` prints "Stream requested by CYCLE START machine
  button" on every status report while the pin reads active (a floating
  input on a bare ESP32 board): a print in a parser, every 125 ms.
- `_GenericGRBL.purgeControllerExtra` sends `$X` with `sendGCode` before the
  purge calls `runEnded()`: while running it is dropped (as it was before
  the rewrite). The order of the purge steps is plugin internals the
  Sender depends on.
- `executeCommand(oline, line, cmd)` (`_GenericController`, `G2Core` with a
  debug print, `SMOOTHIE`): the fallback of the command registry; it decides
  and executes in one call, so `check()` can't tell beforehand if a
  controller command exists.
- `G2Core.parseValues` set `master._update = True`, which did nothing
  (`_update` only knew "toolheight"/"TLO"); removed with `_update`.
