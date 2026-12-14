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
