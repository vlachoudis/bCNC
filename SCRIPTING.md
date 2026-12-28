# Scripting

bCNC understands a few things on top of plain G-code: variables,
expressions, sandboxed python (`%`), full python (`%%`) and a couple of
directives. They work the same everywhere: in a loaded program, in the
terminal and in the user buttons.

Lines are evaluated one by one, **when they are about to be sent**, so a
line can use the result of the lines before it (e.g. the position after a
move or a probe).

## Variables and expressions

`#name = value` sets a variable, `#name` or `[expression]` uses it in G-code:

```gcode
#depth = 2.5
#dia = 6
#101 = 25

G0 X#101 Y[#dia / 2]          ; -> G0 X25 Y3.0
G1 Z-#depth F[100 * 2]        ; -> G1 Z-2.5 F200
G1 X[sqrt(#dia**2 + 8**2)]    ; -> G1 X10.0
#r = #dia / 2  (radius)       ; comments are fine
```

`#name` and `_name` are the same variable (`#dia` is `_dia` in python).

Expressions can read the variables of bCNC, e.g. the current position:

```gcode
G0 X[wx + 10]                 ; 10 mm right of where the machine is now
G53 G0 Z[prbz + 1]            ; 1 mm above the last probe point
```

Useful variables: `wx wy wz` (work position), `mx my mz` (machine
position), `prbx prby prbz` (last probe, machine position: use them with
`G53`), `wcox wcoy wcoz` (work offset),
`TLO`, `tool`, `diameter`, `cutfeed`, `state`.

Functions: `sin cos tan asin acos atan atan2 sqrt floor ceil pi abs round
min max int float pow`, operators `+ - * / // % **`, comparisons and
`x if condition else y`.

## `%` python lines (sandbox)

A line starting with `%` is a small piece of python, safe to run from any
file: only math, your own `_variables`, `entry()` and `print()`.

```gcode
%_d = entry("Hole diameter [mm]") / 2    ; asks the user (popup)
G2 X[_d] I[_d / 2]

%_z = wz if wz < 0 else 0
%_a, _b = 1, 2
%_n = round(prbz, 1)
%print("probed Z is", prbz)              ; prints to the terminal
```

Cancelling the `entry()` dialog stops the program.

Not allowed in `%` lines (the program is refused before it starts):

```gcode
%wx = 5              ; only _variables can be set, bCNC's are read-only
%import os           ; no imports, no files, no attributes
%if wx > 0: _a = 1   ; no statements, use "x if c else y"
%print("a" + "b")    ; strings only as arguments of print() and entry()
```

## `%%` python lines (full python)

A line starting with `%%` is full python, it can do anything bCNC can.
Available: `app` (the bCNC application), `os`, `system()`.

```gcode
%%app.setStatus("Roughing done")         ; status bar
%%system("notify-send 'bCNC' 'Job done'")  ; shell command, waits for it
%%import math; _h = math.hypot(3, 4)
G0 X[_h]
```

`system()` waits until the command ends. An exit code other than 0 stops
the program (`system("cmd &")` does not wait).

Where `%%` runs:

- **Terminal and user buttons**: always (you typed it).
- **Loaded file**: on **Run** bCNC lists the `%%` lines of the file and
  asks if they may run. Answer No and nothing runs.
- **Pendant**: never.

## Directives

```gcode
G0 X10
%wait                       ; wait until the machine finished the moves
%_x = wx                    ; ...so wx is the position after G0 X10

%msg Insert the 6 mm end mill   ; message in the status bar

%state                      ; ask the controller for its modes ($G of GRBL),
%wait                       ; ...feed, spindle... are then in the variables
```

Put `%wait` after a probe too, before using its result. Without it `prbz`
is still the point of the previous probe:

```gcode
G91 G38.2 Z-5 F100
%wait                       ; wait until the probe is done
G53 G0 Z[prbz + 1]          ; 1 mm above the point just probed
G90
```

After every `M6` (tool change sent to the controller) the program waits by
itself, as if `%wait` followed it.

GRBL refuses `$` commands (`$H`, `$x=`...) while the machine moves
(error:8, "Not idle"): put `%wait` before them.

## Terminal and user buttons

The terminal and the user buttons accept everything above, plus bCNC
commands (see [CommandLine](CommandLine)), one per line:

```
HOME
G0 X0 Y0
%wait
%_x = entry("Move X by")
G91 G0 X[_x]
G90
```

Lines starting with `$`, `{` or `@` go to the controller as they are
(`$H`, `$$`, JSON of g2core...).

Some lines act at once instead of waiting in the queue, also while a
program runs. They must be **alone** (a single line in the terminal or the
only line of a button):

```
!                ; feed hold
~                ; resume
?                ; status report
STOP             ; stop the run
PAUSE / RESUME
RESET
SENDHEX 85       ; send the byte 0x85
RUN              ; run the loaded program
```

While a program runs, other lines typed in the terminal are refused
(except during a manual tool change of grblHAL: jog, touch off, `$TPW`...).

## Variables: where they live

```
terminal:  #safe = 5          stays until a new file is loaded
file:      G0 Z#safe          sees the terminal's #safe
file:      #safe = 10         only for this run, the terminal still has 5
```

The editor preview evaluates `#var =` and `[expr]` lines, it does not run
`%` and `%%` lines (it cannot know what `entry()` would return).

## Errors

An error stops the program: an unknown variable, a refused line, a
cancelled `entry()`, a failed `system()`, an `error:`/`ALARM` of the
controller. The line and the reason are shown in red in the terminal and in
the state of the DRO:

```gcode
G0 X[#nope]      ; name '_nope' is not defined -> the run stops here
```

## Changes in 1.0.4

- `%` lines run in the sandbox: files and buttons using `%import`,
  `%app...` or `%os.system` are refused before they run, use `%%` for them.
- A file with `%%` lines asks on **Run** before they may run.
- Macros and terminal lines wait after `M6`, like jobs always did.

| Before 1.0.4 | Now |
| :-- | :-- |
| `%import os; os.system("xterm")` | `%%system("xterm")` |
| `%_v = app.entry("Diameter")` | `%_v = entry("Diameter")` |
| `%print("x")` | `%print("x")` (same, into the terminal) |
| `%app.setStatus("hi")` | `%%app.setStatus("hi")` or `%msg hi` |
| `%if running` | not needed: `%` lines never run in the preview |
| `%update ...`, `%global ...` | not needed |
| `%%` in user buttons | `%` (sandbox) or `%%` (full python), both work |
| python ran when the line was queued | runs when the line is reached |
