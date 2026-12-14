# Sender rewrite plan

Status: **frozen** 2026-12-14, baseline `master` at `fc4de2e7`.
Issues: #1304 (python of a macro runs before its G-code, `%wait` does nothing),
#2013 (opening a file runs its python).

This file is the whole brief: a fresh session should be able to implement it
from here, without the conversation that produced it.

## 0. Purpose

**The main goal is simplification.** Today a line can reach the machine by ~6
routes, and each route evaluates it differently, at a different time, on a
different thread (section 2). Bugs like #1304 and #2013 are hard to fix
because every fix has to be repeated per route, and the previous attempts
(section 13) only added a layer of wrappers on top of the routes. This is a
**rewrite of the line handling, not a wrapper**: the old routes are deleted.

The result must be shorter, flatter code that is easy to audit and fix: one
parser/evaluator, one entry point, one place where python runs. #1304 and #2013
are fixed **by construction** of that model, not by extra checks. Features
that don't fit the model are dropped (section 10), not special-cased.

Success criteria (all must hold when done):
- **LoC**: net non-test LoC in `bCNC/` does not grow vs the baseline
  (`git diff --stat fc4de2e7 -- bCNC/`). The new security features (sandbox,
  check, Run question: ~140 lines) are paid for by deletions.
- **One of each**: `interpret()` is the only parser/evaluator of lines,
  `submit()` the only way to queue lines, `realtime()` the only way to send
  realtime bytes. Greppable:
  - no `eval(`, `exec(`, `compile(` outside the sandbox module and the `%%`
    path;
  - no `queue.put` of lines outside `submit`/executor;
  - nothing in `serialIO` evaluates, or knows WAIT/MSG/python.
- **Callers say what they allow**: each caller passes plain keyword flags
  to `submit()` (section 3). No source names, no `if source == ...` chains
  and no source → profile mapping in `interpret`/`submit`/executor.
- **Flat call graph**: a line goes source → `submit` → executor →
  `interpret` → pump. No adapter layers between them.
- All CI test suites pass (section 12), only tests of removed behaviour
  rewritten, plus the new tests of section 12.

## 1. Goals (behaviour)

- One path for every line that reaches the machine, one interpreter for every
  line that is evaluated (preview included).
- Everything in a program runs **in order, when reached**: G-code, `%wait`,
  python, commands. Nothing is evaluated at enqueue time.
- Least privilege: a line gets the **lower** of what it asks for (its syntax:
  `%` or `%%`) and what its source allows (flags, permission given on Run). A file
  cannot make itself trusted, and a file that doesn't ask for full python
  never gets it, even with python enabled.
- Untrusted code (files, pendant) runs in a sandbox: it can read machine state,
  read/write G-code variables, do math and call a few listed functions. Nothing
  else, and nothing that could turn the sandbox off.
- Whether a program can run under the current settings is known **before it
  starts** (on Run / button press, before anything is sent), never
  discovered mid-job.
- Full python stays available where the user wrote it themselves: terminal and
  macro buttons. For a job only when the user allowed it on Run; the answer
  is forgotten at the next load or import.
- A file needing full python says so in its own format (`%%` lines), found by
  a plain text scan, so the user is asked before Run instead of the file
  failing in the sandbox.
- A remotely uploaded file can never run full python by itself: loading it
  forgets any permission given before.
- When a program is aborted, the reason stays visible in the GUI.

## 2. Today (baseline `fc4de2e7`)

Routes a line can take, and the route decides when and how it is evaluated:

| Route | Who | Evaluated | Where |
| :--- | :--- | :--- | :--- |
| `bmain.execute()` via `Sender.pendant` queue | terminal, macro buttons (`ControlPage.UserButton.execute`), pendant `cmd=` | at **enqueue**, full python (`os`, `app`) | GUI thread |
| `Sender.queue.put()` raw | pendant `gcode=` (`Pendant.py`) | never | - |
| `Sender.sendGCode()` | widgets, controller plugins (63 calls) | never; dropped while running | - |
| `bmain.run(lines=)` → `CNC.compile` | probe, tool change, calibrate, autolevel scan | at **send**, full python | serial thread |
| `bmain.run()` → `GCode.compile` | job | at **send**, full python | serial thread |
| `CNCCanvas.draw`, `GCode` path calc | file load, editor | full python | GUI thread |

- #1304: macro lines are evaluated one by one at enqueue (`execute`), so `%`
  python and `[wx]` run long before the preceding G-code; `%wait` only reaches
  the queue after the python has already run.
- #2013: preview calls the same full-python `GCode.evaluate()` as the job.
- `[expr]` is a plain `eval()` with builtins (`CNC.vars` as globals), so a
  G-code line like `G0 X[__import__("os").getpid()]` is code execution too
  (verified: evaluates to `G0X<pid>`), not just `%` lines.
- The serial thread interprets python, WAIT/MSG/UPDATE tuples and counts
  "executed" lines (`_gcount`, `_runLines = sys.maxsize` sentinel) to find the
  end of a run. Internal features talk to the GUI by emitting `%global ...` /
  `%update ...` strings (`CNC.toolChange`, `ProbePage` calibrate).

Code map (non-blank, non-comment LoC at baseline) and what happens to it:

| Code | LoC | Fate |
| :--- | ---: | :--- |
| `CNC.compileLine` | 127 | becomes `interpret()`; the `[expr]` bracket tokenizer (~60) is kept |
| `GCode.evaluate`, `CNC.compile` | 48 | deleted |
| `GCode.compile` | ~85 | autolevel, canned cycles, tool policies (~40) kept as a line generator for `submit`, rest deleted |
| `bmain.execute`, `bmain.run`, `checkStop` | 92 | ~25 kept (Run UI: checks, status bar) |
| `Sender.evaluate`, `executeGcode`, `sendGCode` | ~25 | `submit()`; `sendGCode(line)` stays as a one-line wrapper so its 63 callers don't change |
| `Sender.initRun` … `jobDone` | 50 | mostly deleted; stop/purge behaviour kept (section 8) |
| `Sender.serialIO` | 153 | ~100 kept; python, WAIT/MSG/UPDATE tuples, `_gcount` deleted |
| `Sender.ToolChange` | 41 | possibly deleted (step 5) |
| `CNC.toolChange`, `CNC.toolProbe` | 68 | rewritten with callables, same size |
| pendant queue, `_pendantFileUploaded`, `_update` in `bmain._monitorSerial` | ~20 | deleted / replaced by `submit` |

Estimate: ~350-400 lines deleted, ~330-360 added (`interpret` ~100, executor +
`submit` ~120, sandbox + `check` ~90, `%%` scan + Run question + `system()` + pendant
whitelist ~50).

## 3. Model: four primitives

```
 terminal ─┐
 buttons  ─┤                       ┌───────── Executor (GUI thread) ──────────┐
 pendant  ─┼─ submit(lines,flags)─►│ inbox: immediate lines act at once,     │
 widgets  ─┤                       │        the rest goes to one FIFO        │
 job      ─┘                       │ act = interpret(line, flags, vars)      │
                                   │   SEND text → pump queue                │
                                   │   CALL fn   → run now (python, command,  │
                                   │               %msg, internal callable)  │
                                   │   WAIT cond → stop feeding until true    │
                                   │     %wait: plugin cleared sio_wait      │
                                   │     system(): process exited            │
                                   │     M6 (grblHAL): Tool state left       │
                                   └──────────────────────────────────────────┘
 hold/stop/override buttons ─ realtime(op) ─► mcontrol: byte(s) at once
                                   ┌───────── Pump (serial thread) ───────────┐
                                   │ text lines only: char counting, split,   │
                                   │ status poll, parse replies               │
                                   └──────────────────────────────────────────┘
 preview / path calc: interpret(line, no flags, job layer) → draw SEND text
```

1. **`interpret(line, flags, vars) -> action`** - the only parser/evaluator.
   Pure except for what the flags allow. Used by preview, job, MDI, macros,
   pendant alike. In compile-only mode it is `check(program, flags)`: what
   would be refused, before anything runs.
2. **`submit(lines, *, sandbox=False, python=False, commands=(),
   job=False)`** - the only way to put anything on the
   machine. Replaces `execute`, `sendGCode`, `run`, `run(lines=)`, pendant
   queue, raw `queue.put`. Callable from any thread (the pendant's HTTP
   thread): it only puts the program into a thread-safe inbox that the
   executor drains on the GUI thread.
   - `lines`: list, or generator (job). Items are strings or internal
     callables.
   - `sandbox`: `%` lines allowed (always sandboxed).
   - `python`: `%%` lines allowed (full python).
   - `commands`: allowed command names, anything supporting `in`: `()`
     (default, none), a whitelist set, or the command registry dict itself
     (`app.commands`, all).
   - `job`: exclusive (section 8), with its own variable layer (section 6),
     progress and line highlighting. Otherwise variables go to the session.
   - `#x=` and `[ ]` (sandbox, without `entry`/`print`), G-code, `%wait`/`%msg` and realtime are always
     allowed. The defaults are the safest: a caller opens up only what it
     needs.

   The caller knows where its lines come from, so it passes the flags
   itself; there is no source → profile table. The docstring of `submit()`
   lists the calls (= the table of section 4):
   ```
   # terminal, macro button:  submit(lines, sandbox=True, python=True, commands=app.commands)
   # job:      submit(gen, sandbox=True, python=app.pythonAllowed, job=True)
   # probe, tool change, calibrate, autolevel scan:  submit(lines, job=True)
   # pendant:  submit(lines, commands=PENDANT_COMMANDS)
   # widgets, controller plugins, internal sequences:  submit(lines)
   # preview:  not submit(), interpret(line, flags=none, vars=job layer)
   ```
   If the flag combinations ever grow complex, a few named presets may be
   added; not before.
   The executor knows three actions only: `SEND`, `CALL` and `WAIT(cond)`.
   `%msg` and commands are `CALL`s; `%wait`, `system()` and the grblHAL tool
   change are the same `WAIT` with different conditions.
3. **`realtime(op)`** - hold, resume, stop/reset, status, overrides, door,
   jog cancel. Never queued; the controller plugin maps op → bytes (the
   existing `mcontrol.feedHold()`, `resume()`, `softReset()`, ...).
   **Immediate lines**: a fixed table next to `interpret`: `! ~ ?` and
   `STOP PAUSE RESUME RESET SENDHEX` (→ `realtime(op)`), plus `RUN`
   (→ `app.run()`). They control the machine or the job, they are not part
   of a program:
   - allowed only as a submission of exactly one line (a terminal line, a
     pendant button, a one-line macro button). They act when the executor
     takes the submission from the inbox, before anything queued, also
     during a job;
   - inside a multi-line program they are refused by `check()` (nothing of
     the program runs).
   So RUN never runs inside a program and jobs can't nest. Controller
   one-shot commands like `$SLP`, `$C`, `$100=100`, `$H` are not immediate:
   they are ordinary lines sent in order through the FIFO (not a job, no
   exclusivity), so no per-controller list is needed.
4. **Pump** (`Sender.serialIO`) - knows only text lines. No python, no
   WAIT/MSG tuples, no `_gcount`. End of a run = executor exhausted the
   program and pump is idle.

Internal features (tool change, calibrate, probing, autolevel scan) submit
G-code strings, `%wait`, `%msg` and **python callables** (trusted by nature)
instead of `%global TLO; TLO=...` / `%update TLO` strings.

## 4. Profiles (what each caller passes)

"Profile" below means the set of `submit()` flags a caller passes. The
columns are callers, not a lookup table in the code.

| Line | Example | Preview (load, editor, path calc) | Job (stream file) | MDI: terminal, macro button | Pendant (HTTP) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| G-code, `$` line, comment | `G0 X10 Y10`, `$H`, `(x)` | drawn | sent | sent | sent |
| Variable assign | `#101=35.0`, `#dia=35.0` | sandbox (job layer) | sandbox (job layer) | sandbox (session) | sandbox (session) |
| Expression use | `G0 Y#101`, `G0 Y[acos(#dia*23)+90]` | sandbox | sandbox | sandbox | sandbox |
| Sandboxed python | `%_d=entry("diameter")/2` | skipped | sandbox | sandbox | refused (sandbox possible later) |
| Full python | `%%import os; os.system("xterm")` | skipped | only if allowed on Run, else job not started | **full python** | refused |
| Flow control | `%wait`, `%msg text` (also `%%wait`, `%%msg`) | skipped | in order | in order | in order |
| bCNC command | `HOME`, `LOAD f`, `QUIT` | skipped | not a command (sent as G-code, controller errors) | in order | remote whitelist only |
| Immediate | `!`, `~`, `?`, `STOP`, `PAUSE`, `RESUME`, `RESET`, `SENDHEX 85`, `RUN` | skipped | never (job text is never immediate) | at once if alone, else program refused | at once if alone, else refused |
| Internal callable | tool change, calibrate | - | trusted | trusted | - |

Notes:
- **`%` vs `%%` is a request, the profile is a ceiling.** `%` always runs in
  the sandbox, everywhere, even in a macro button or with python enabled.
  `%%` asks for full python and runs only where the profile allows it (MDI,
  buttons, a job with python enabled); elsewhere the whole program is
  refused. So a downloaded file without `%%` never runs unsandboxed.
- **`%%` is the file format marker.** "Needs python" = some line starts with
  `%%` (after whitespace). A text scan, no parsing of the code, and
  `grep '^%%'` tells the same outside bCNC. The contract for authors: code
  needing more than the sandbox goes in `%%` lines.
- **Allowing python for a job: a question on Run** (no `python` setting in
  bCNC.ini, no toggle widget):
  - Run scans for `%%` lines. None: the job runs, `%` sandboxed, nothing
    asked.
  - Some, not allowed yet: a dialog "This file runs N lines of unrestricted
    python (`%%`), with full access to your computer. Only allow files you
    trust." listing the first lines, buttons **Cancel** (default) and
    **Allow and run**.
  - The answer is a bool `app.pythonAllowed`, kept until the next load,
    reload or import (one reset in the load code). Rerunning the same file
    doesn't ask again.
  - Kept in the app, not in `CNC.vars`; nothing reachable from a job, the
    sandbox or the pendant can set it.
  - No special case for the pendant: its RUN is the same `app.run()`, so
    the question pops up on the machine's screen and only someone there can
    allow it. An uploaded file can't run full python by itself, as the
    upload is a load and clears the permission; no extra rule for uploads.
- Per line rather than a file header: it survives copy-paste, IMPORT and
  block merging in the editor, and a file can mix lines (only the `%%` lines
  get full python). A header would be a second thing to keep in sync and
  would get lost when blocks are moved between files.
- Compatible: the old wiki told users to write every `%` line as `%%` in
  buttons, so existing buttons already ask for full python, and get it.
  `%%wait` / `%%msg` mean `%wait` / `%msg`. Buttons or files using `%` with
  `app.entry`, `float()` of strings, `%if running` etc. are refused by
  `check()` with a message pointing to `entry()` or `%%`.
- **Check before running** (`check(lines, flags)`, the same `interpret` in
  compile-only mode). Not part of the "needs python" detection, that is the
  `%%` scan only; this catches broken files: every `#`/`[ ]`/`%` line is
  compiled by the sandbox compiler (it has to be parsed to run anyway, this
  just does it earlier), so a file using e.g. `import` in a `%` line is
  refused with the lines listed, not halfway. Called in two places only:
  `submit()` for list programs (buttons, MDI, pendant: nothing of the
  program runs) and Run for the editor's lines (the job generator is not
  iterated twice). Only runtime errors (division by zero, undefined
  variable, `entry()` cancelled, controller `error:`) can still stop a
  program midway.
- Pendant remote whitelist: `HOME UNLOCK RESET RUN PAUSE STOP` + realtime
  (the buttons in `pendant/*.html`). Its `gcode=` and `cmd=` parameters both
  go through `submit(lines, commands=PENDANT_COMMANDS)`. No file, config or
  app commands, no
  `USER n`. Today the pendant's free-text "Command" box reaches all of
  `execute()` (any command, `USER n`, `%` python); that is not kept. Pressing
  macro buttons remotely can be added later as one whitelist entry (button
  code is defined locally, the pendant only triggers it).
- Immediate names are one small table next to `interpret` (section 3), not
  a flag on each command registration.

## 5. Line language (what `interpret` accepts)

Classification order of a line (first match wins):
1. Immediate: a name of the immediate table (only valid as a one-line
   submission).
2. Raw: `$...`, `{...}` (g2core JSON), `@...` - sent as is, no expressions.
3. `%wait`, `%msg` (one or two `%`).
4. `%%<python>`, then `%<python>`.
5. `#name = expr` assignment.
6. G-code (today's `GPAT` pattern), with `[expr]` and `#var` substituted.
   Comments `( )` and `;` stripped as today.
7. Command word (registry with abbreviations as today, then
   `mcontrol.executeCommand`), only where the profile allows commands.
8. Otherwise: error "unknown command".

Meaning:
- `#name` and `#123` are G-code variables, same namespace as python `_name`,
  `_123` (case-sensitive, as today). `X#1` = `X[#1]`, `X-#1` = `X[-#1]`.
- `[expr]` inside a G-code line: expression, nested `[ ]` act as `( )`.
  Results are formatted with `CNC.digits` as today.
- `%wait` - barrier: nothing after it is fed until the controller plugin
  says all sent lines are done. How it knows is per controller (Grbl:
  status Idle with an empty buffer, Marlin: the ok of an `M400`, Smoothie:
  status and buffer), so the plugin decides, not the executor (section 9).
  Alarm or error while waiting = program aborted.
- `%msg text` - status message, in order. `%msg` alone clears it; cleared at
  the end of the program.
- `%<python>` - sandboxed statement(s) (section 7).
- `%%<python>` - full python, if the profile allows it. Its namespace adds
  `app`, `os` and `system(cmd)`: runs an external command (shell, like
  `os.system`) in order; the executor waits for it to exit without blocking
  the GUI (`WAIT` until the process exited), non-zero exit = error = program
  aborted.
  `system("cmd &")` to not wait. Never available to `%`, preview or pendant.

## 6. Variables

`#x` = `_x`, two scopes:
- **Session**: written by MDI, macro buttons, pendant. Lives until bCNC quits.
  E.g. a button that asks for `#dia` before a job.
- **Job**: a job (and its preview) starts with an empty layer on top of the
  session (`collections.ChainMap`). Reads look in the job layer, then the
  session; writes go to the job layer only. Dropped when the job ends (or the
  preview is drawn), so files can be parametric (`#dia=35` then
  `G0 X[#dia]` previews fine) without leaking into the next job or changing
  the session.
- **Machine/app state** (`CNC.vars`: `wx wy wz mx my mz prbx prby prbz state
  feed spindle tool safe toolchangez ...`): read-only to all sandboxed code.
- **Internal programs** (tool change, calibrate, probing, autolevel scan) see
  no user variables at all. Per wiki/Tool-Change they are fixed built-in
  sequences driven by configuration:
  - they read configuration and machine state from `CNC.vars`
    (`toolchangex/y/z`, `toolprobex/y/z`, `tooldistance`, `prbfeed`, `wx..`,
    `prbz`);
  - what they remember for later belongs to bCNC and is written to
    `CNC.vars` by their trusted callables: `toolheight`, `toolmz`
    (Calibrate), `TLO` (TLO policy); the callable also refreshes the GUI
    (what `%update` did);
  - their temporaries (the position saved before the change, `_x,_y,_z`
    today) become locals of the callable, so a tool change in the middle of
    a job neither reads nor overwrites the job's `#` variables.
- Undefined variable: runtime error (program aborted). In preview the line is
  not drawn and the error is logged, not fatal.

## 7. Sandbox

Implemented as an AST whitelist on `ast.parse`, then `eval/exec` with
`{"__builtins__": {}}`. **One sandbox, one compiler** for `[expr]`, `#x=` and
`%` lines (`#x = expr` is just `%_x = expr`). The only difference between
callers is the namespace: `entry()` and `print()` are there only where `%`
lines are allowed (`sandbox=True`), so preview and the pendant can't pop a
dialog.

- Nodes: number constants, names, arithmetic/compare/bool ops,
  `x if c else y`, calls of the names below, assignment (also tuple
  unpacking) to `_`-names, several statements per line with `;`.
- Names: variables, `CNC.vars` (read), math (`sin cos tan asin acos atan
  atan2 sqrt abs round floor ceil min max pi int float` - radians, as
  python), `entry(prompt)` (dialog, returns a number; cancel = error),
  `print(...)` (terminal). String constants only as direct arguments of
  `entry`/`print`. (No `msg()`: that is `%msg`.)
- Refused: attributes (`app.`, `x.__class__`), subscripts, imports, lambdas,
  comprehensions, f-strings, walrus, `global`, any other call, keyword
  arguments, assigning a name not starting with `_`, writing `CNC.vars`.
- No freezing the GUI: `**` goes through a guarded pow (|exponent| bounded);
  no string operations exist (see above).
- `app.pythonAllowed` lives outside anything the sandbox, a job or a remote
  command can write.

## 8. Execution rules

- Executor runs in the GUI thread (Tk-safe `entry()`, commands, callables).
  It ticks fast (~10 ms) while a program is active, else at the existing
  monitor rate (200 ms), so a `%wait` doesn't cost 200 ms. It feeds the pump
  ahead until a WAIT, or until the pump queue holds enough lines to keep the
  controller busy.
- **Not reentrant**: a modal dialog (`entry()`, the Run question, a message
  box of a command) runs the Tk event loop, so executor ticks fire inside
  it. A busy flag makes such a tick return at once; the program continues
  only after the `CALL` returned.
- **No nested jobs.** `submit(job=True)` raises an error unless the FIFO is
  empty, no program is executing and the controller is Idle. From the Run
  button (or an immediate RUN) the error is a message box. From inside a
  running program (e.g. `%%app.run()`, a command handler starting a probe)
  it is an error of that line, so the program is aborted. RUN can't appear
  in a program at all (immediate lines, section 3).
- Other `submit()` calls from inside a `CALL` (a macro line submitting
  G-code) only land in the inbox and are taken after the current line.
- Expressions see state **as of the moment they are fed**; to read the result
  of motion, put `%wait` before. (Documented; this is what #1304 needs.)
- **Job** (exclusive): starts only with an empty FIFO and an Idle controller.
  Run while on Hold or in a tool change = resume, as today. While a job runs,
  other submissions are refused with a message, except immediate ones and
  except during a grblHAL tool change (Tool state, #1602), when MDI goes
  straight to the pump.
- **MDI, macros, pendant, widgets** (non-exclusive): appended to the FIFO in
  order; one button = one atomic append, so clicks don't interleave.
- **One abort path** for errors and STOP: clear the whole FIFO (all
  programs), stop/purge the controller as `stopRun` does today when
  something is still moving, end the run. Errors: eval error, `entry()`
  cancelled, `system()` non-zero, controller `error:`/`ALARM`.
- **The reason stays visible**: an abort by error puts the line and the
  message in the terminal (red, as today) and in `CNC.vars["errline"]` /
  `["errcode"]`, which the DRO state label already keeps showing in
  Idle/Check until the next Run or `clearError()` (commit `2293cd02`), and
  "Run aborted: <line>" in the status bar (`runEnded`). STOP by the user is
  not an error and shows "Stopped". Refusals by `check()` (before anything
  runs) are a message box listing the lines.
- Kept from today, must not regress: run end messages and `[Events] onstop`
  hook (`runEnded`), purge after the job when the controller returns to Idle
  (#1035), compile/stream abort handling (`compileAborted`), stale counters
  after a reset (#710), end of run on error/alarm (#642), modal tracking
  (#1208), progress bar, job line highlighting (acked lines mapped back to
  (block, line)), buffer bar.

## 9. Kept as is (out of scope)

- Controller plugins and their reply parsing, `sendInternal` lines of
  Marlin/RRF, split lines, feed override for controllers without one.
  **Exception, done in step 2**: the plugins write sender internals that
  this rewrite removes or changes. Only these spots change, each to the
  smallest replacement:
  - `master.sio_wait` (GRBL0, GRBL1, G2Core, SMOOTHIE, `_GenericMarlin`):
    the `%wait` protocol is kept as is. The executor sets the flag at a
    `%wait` (instead of `serialIO`), the plugin clears it when its
    controller is done, exactly as today; the `WAIT` condition is "flag
    cleared". No plugin logic changes.
  - `master._gcount += 1` (all of them): deleted. Progress and end of run
    come from the pump (lines acked = entries popped from `sline`).
  - `master._stop = True` on `error:`/`ALARM`/reset banner
    (`_GenericController`, MARLIN, `_GenericMarlin`): becomes
    `master.abort(reason)`, the one abort path (section 8). It now aborts
    any program, not only a job (`if master.running` → "a program is
    executing"; the tool-change exception for errors of user commands
    stays).
  - `master.runEnded()` (`_GenericController.purgeController`, G2Core,
    `_GenericMarlin`): calls the end of run of the executor.
  The rest of the plugin API (37 methods in `_GenericController`, Grbl names
  in the generic class, `sendGCode`/`serial_write` mixes) is not touched:
  its cleanup is a separate task **after** this rewrite, when the executor
  shows which interface it really needs. **While implementing, keep notes**
  in `CONTROLLERPLAN.md` (next to this file) of everything found that the
  controller API should do better: workarounds the executor or pump needed,
  sender internals a plugin still reads, duplicated logic between plugins,
  naming, methods that turned out unused. One bullet per finding with the
  file/method, so the controller cleanup can start right after from that
  list.
- `[Events] onstart/onstop` shell hooks (local config, trusted).
- Autolevel, canned cycle expansion, tool policies: they produce lines for
  `submit`, their logic doesn't change.
- Terminal history, command registry and abbreviations, pendant `/state` and
  other read-only endpoints.

## 10. Dropped

- `%if running` (just python; preview never runs `%`), `%update` and
  `%global` (internal callables instead).
- Free-form access from the pendant to commands and python.
- `app.*` in the sandbox (`app.entry` → `entry`, `app.setStatus` → `%msg`);
  `sys.stdin` / `raw_input` input from the old wiki.
- `python = 1` style global trust setting.
- Commands inside job files.
- Expressions in `$` lines.
- Fanuc macro B beyond `#vars` and `[expr]`: no `IF/GOTO/WHILE`,
  `EQ/NE/GT...`, numbered ranges (local/common/persistent), system variables
  (`#5021`...), degree trig.
- Evaluation in the serial thread.

## 11. Decisions (and why)

1. Preview evaluates `#x=` and `[ ]` in the sandbox, skips `%` and `%%`:
   parametric G-code previews, nothing interactive runs.
2. Pendant refuses `%` and `%%`; sandboxed `%` can be enabled later by
   passing `sandbox=True` in the pendant's `submit()` call.
3. Job variables live in a job layer, dropped when the job ends.
4. An error aborts the program (a machine should not continue on a guess).
5. No macro buttons from the pendant for now (not a feature of the current
   pendant pages, only a side effect of its free-text box).
6. `%` = sandbox always, `%%` = full python when the profile allows. A `%%`
   line is also the marker that a file needs python. Trust can't be derived
   from where a file came from, so the file declares what it needs and the
   user decides per load.
7. No `python` setting in bCNC.ini: Run asks when the file has `%%` lines,
   the answer is forgotten at the next load. No trust list (hashes of
   trusted files) for now; it would only change the job's `python` flag, so
   it can be added later without changing the model.
8. Internal programs see no user variables (section 6).
9. Explicit `%wait` rather than an implicit barrier before every `%` line:
   compatible with existing files, and a `%` line mid-cut doesn't stop the
   machine.
10. One sandbox (one compiler, the namespace differs), not two levels.
11. Immediate lines (`! ~ ? STOP PAUSE RESUME RESET SENDHEX RUN`) = a fixed
    small table, acting at once, only as a one-line submission; controller
    one-shot commands (`$SLP`, `$C`, `$100=...`) are ordinary in-order lines.
12. Executor actions: `SEND`, `CALL`, `WAIT(cond)` only.
13. `submit()` flags: `sandbox`, `python`, `commands`, `job`. A job is
    exclusive and has its own variable layer; one flag, not two.
14. No nested jobs: starting a job from inside a running program is an
    error that aborts that program. Not a use case worth its danger; a
    macro can set session variables, then the user presses Run.

## 12. Implementation

Working rules:
- Branch from `master` (baseline `fc4de2e7`). Don't base on the branches of
  section 13.
- Run the repo, not an installed bCNC: `PYTHONPATH=bCNC:bCNC/lib`.
- Tests as CI runs them (`.github/workflows/ci.yml`):
  ```
  python -m unittest discover -s unittests/controller_tests -v
  python -m unittest discover -s unittests/cnc -v
  python -m unittest discover -s unittests/cam -v
  python -m unittest discover -s unittests/integration -v
  python -m unittest unittests/test_circular_dependencies.py -v
  ```
  Directly affected: `unittests/integration/test_streaming.py`,
  `test_sender_parse.py`, `test_marlin.py`, `unittests/cnc/test_CNC.py`,
  `test_toolchange.py`, `unittests/controller_tests/mocks.py`.
- One commit per step, each step deletes what it replaces (no old path left
  "for compatibility"). Commit messages reference `issue #1304` /
  `issue #2013`. No `Co-Authored-By` trailer. Don't push.
- Keep the diff minimal: don't reformat or refactor code outside the line
  handling. If a change makes the diff grow without removing a route or a
  flag, it's the wrong change.
- Check the LoC criterion (section 0) after each step.
- Add to `CONTROLLERPLAN.md` whenever the controller API gets in the way
  (section 9). Don't fix it in this rewrite unless the step can't be done
  without it; note it instead.
- Regrouping code into files/classes is allowed where it simplifies: code of
  unrelated features shouldn't share a file or class for no reason (e.g.
  the line handling is spread over `CNC.py`, `GCode.py`, `Sender.py` and
  `bmain.py` today, mixed with geometry, editing and GUI code). But no swarm
  of tiny files either: e.g. one module for `interpret` + sandbox + `check`,
  and the executor next to the pump, would be sane. Not required; do it
  when it makes the rewrite clearer, as a move without changes where
  possible so the history stays readable.

Steps (acceptance in brackets):
1. **Sandbox, `interpret()`, `check()`**; preview and `GCode` path calc use
   them with no flags (`#x=` and `[ ]` only). [#2013 tests; sandbox tests;
   a parametric file previews correctly.] The job still streams through the old path
   until step 2; that is the only temporary duplication allowed.
2. **Executor and `submit()`**; move all sources to it; pump text-only.
   Delete `bmain.execute`'s evaluation, `run(lines=)`, the pendant queue, raw
   `queue.put`, WAIT/MSG/UPDATE tuples, `_gcount`, the `_runLines` sentinel,
   `GCode.evaluate`, `CNC.compile`, evaluation in `serialIO`. [#1304 test;
   all streaming tests; STOP during a job; job end purge.]
3. **Internal callables** for tool change, calibrate, probing, autolevel
   scan. Delete `%global`, `%update`, `Sender._update`. [`test_toolchange`
   adapted; tool change mid-job leaves job variables untouched.]
4. **`%%` scan and the Run question, `system()`, pendant whitelist.**
   [`%%` and pendant tests.]
5. **`ToolChange` class**: with a WAIT after M6 no program line should be in
   the controller during a grblHAL tool change, so its held-lines
   bookkeeping may go. Remove only if verified on grblHAL (hardware or
   simulator); otherwise keep it.
6. **Docs** (section 14). Review `CONTROLLERPLAN.md` so it is ready to
   start the controller API cleanup as the next task.

New tests:
- Sandbox refuses: `__import__("os")`, `().__class__`, `getattr(x, "y")`,
  `open("f")`, `[x for x in ()]`, `lambda: 0`, `f"{wx}"`, `(_a := 1)`,
  `global _a`, `a = 1`, `wx = 1`, `_a[0]`, `9**9**9`, `"a" * 10**9`.
- Sandbox allows: `#a=1`, `G0 X[acos(#a/2)*2]`, `G0 X#a`, `%_a,_b = wx,wy`,
  `%_d = entry("d")` (mocked), `%print(_a)`.
- #2013: preview of a file with `%%import os...`, `%import os`,
  `G0 X[__import__("os")...]` executes nothing.
- #1304: macro `G0 X1` / `%wait` / `%_x = wx` / `G0 Y[_x]` with a mocked
  controller: `_x` is the position after the move.
- Scopes: job `#` variables gone after the job; session unchanged by a job
  and by a preview.
- `%%`: Run of a `%%` file asks, Cancel = nothing sent; once allowed, `%`
  lines still sandboxed and a second Run doesn't ask; load/import forgets
  the permission.
- Pendant: `%` and `%%` refused, a non-whitelisted command refused.
- Reentrancy: while `entry()` is open (mocked modal loop running ticks), no
  further line of the program is fed.
- Immediate: a one-line `!` / `STOP` acts before queued lines, also during
  a job; a multi-line macro containing `RUN` or `!` is refused, nothing of
  it runs; `$SLP` is queued in order.
- No nested jobs: `%%app.run()` in a macro aborts the macro, no job starts;
  pendant RUN of an idle machine starts the job.
- Abort: after an error the errline/errcode stay on the DRO in Idle.
- Errors: undefined variable mid-macro aborts the rest; `system()` with a
  non-zero exit aborts.
- STOP from the terminal during a job bypasses the FIFO and clears it.

## 13. Prior attempts (don't repeat)

Local branches `safe-preview` (and `-v2`..`-v4`, `-old`, `-backup`),
`issue-2013-safeeval`, `pendant-security`. They kept the existing routes and
unified them behind wrappers and per-source switches; the code grew instead
of shrinking. Their tests (`unittests/integration/test_execute.py`,
`test_pendant.py` on `safe-preview`) may be reused as ideas, not their
design. `command-flow.mmd` (untracked) draws the routes of `safe-preview`,
not of the baseline.

## 14. Docs to update afterwards

- wiki/Scripting: profiles table, `%wait` semantics, sandbox function list,
  `%` vs `%%` and the question on Run, `system()`, drop `%update`,
  `app.*`, stdin examples.
- wiki/CommandLine: mark realtime commands, pendant whitelist.
