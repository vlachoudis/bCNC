# bCNC changelog

There are too much commits, so i've created this brief overview of new features in bCNC.

## 1.0.5
- Breaking changes:
  - Cut: the ramp is set by its angle in degrees (3 by default) instead of its length in tool diameters. A negative number is still the absolute length
- New features
  - Button to highlight vertices
  - Voronoi for PCB isolation is now separate plugin
  - Continue a job from any line #805
  - V-Carving, B-Carving, V-Inlay plugin
  - End mill database: new Tip field. The diameter of a V-bit is now the largest one it cuts, not the one of its tip, and the shank diameter is only informative (please update your V-bits). Offset, Pocket etc. use the tip of a V-bit, or its diameter when the tip is not set
  - Overcuts also work in corners made of arcs
  - Engagement plugin: measures the radial, axial and volumetric engagement of the tool on every line, colors the toolpath by it and exports the g-code annotated with it. The typical engagement is found in the toolpath, lines over it by more than a tolerance are listed
  - Adaptive plugin: new algorithm keeping the engagement of the tool constant, instead of a spiral morphed into the shape of the pocket. Configurable stock for the finishing pass, overcuts
  - Cut enters the material in a helix where the path has it marked by `(helical-entry-start)` and `(helical-entry-done)`, with any strategy. The Adaptive plugin marks its paths
  - Cut keeps the cut-here marks, so the block can be split after it too
  - DXF import puts the holes of an outline (closed shapes directly in it, in the same layer) in one block with it, so Offset, Adaptive and V-Carving work without marking them as islands. Use Split to get a block per shape. Compound paths of SVG files can be split too
- Bug fixes:
  - Join leaves out the Header and Footer when they are selected too (e.g. by Select all)
  - Tabs tool used on tabs, to change their height, no longer turns them into plain islands
  - Full circles are written as two arcs: by rounding, GRBL could take one for a tiny arc and skip it, so a helix went straight down

## 1.0.4
- Breaking changes:
  - Application data are now moved to `~/.config/bCNC/` directory (`%APPDATA%\bCNC\` on Windows)
  - `%` python lines run in a sandbox (math, `_variables`, `entry()`, `print()`); imports, `app` and `os` need `%%` lines, see [Scripting](https://github.com/vlachoudis/bCNC/wiki/Scripting)
  - A file with `%%` lines asks on Run before they may run
  - Macros and terminal lines wait after M6, like jobs
- Improvements:
  - Several files on the command line: the first is opened, the others imported into it, probe and orient files loaded alongside
  - One geometric tolerance (0.00001) everywhere: offsets (Profile, Pocket, Cut, Tabs) behave the same at any coordinates
  - DXF import joins ends of lines and arcs closer than 0.01 mm into one point, the contours are closed exactly
  - Move, Rotate and Mirror keep the precision of the code (7 decimals), only Round rounds
  - Import has a drop down of the recent files, the same as Open; imported files are added to them
- Bug fixes:
  - Python of a macro ran when the macro was queued, before the moves above it; it runs when reached now #1304
  - Opening or previewing a file ran its python #2013
  - The bounding box of an arc was the one of its whole circle: Center, Scaling and Gerber import were off on shapes with arcs
  - Arcs with a negative R (more than half a circle) were drawn, autoleveled and used by CAM as arcs around their start point
  - A tiny arc could be written, rounded or edited into a full circle, cutting through the part
  - Scaling dropped the spindle and laser commands (M3/M4/M5, S, F) for its own: with a laser it stayed off and the travels cut. Only the coordinates are scaled now, arcs stay arcs #1200
  - Mirror reversed the arcs of the plane of the other axis (G19 ones by Horizontal, G18 ones by Vertical)
  - `bCNC -l` and `-r` found no recent files, `-l` failed with less than 10 of them, `-R` was refused
  - Stop and the end of a job froze the GUI for 2 to 12 s with GRBL (1 s with g2core) while the controller was stopped and reset
  - Stop did not unlock GRBL afterwards: its `$X` was refused while the run was ending
  - Smoothie and GRBL 0.9: the end of a job was not noticed, the modes were not restored after it (#1208)
  - The cycle start button of the machine was reported on every status report while held
  - A Smoothie console command unknown to the controller plugin failed when reached, now the program is refused before it starts
  - FluidNC (banner "Grbl 4.1") was not recognized: bCNC stayed "Connected" with the GRBL0 plugin
  - A job refused (controller in ALARM...) said only "not Idle", now the state is shown
  - Grbl 0.9: Stop during a long deceleration reset the controller while moving (ALARM, position lost)
  - Marlin: the end of a job sent M410 (quick stop) and a 1.1 s dwell; nothing moves then, so they are sent only on Stop
- For plugin developers:
  - bpath: `EPS` is 1e-5, an absolute distance, `EPSV` is removed; `eq()` compares the absolute distance; `split2contours()` moves the ends it joins onto each other
  - Controller plugins: the API is described at the top of `controllers/_GenericController.py`; a plugin reports to the Sender (`status()`, `ack()`, `error()`, `controllerReset()`, `probed()`, `cycleStart()`) instead of setting its flags, opens its own connection (`openSerial()`), lists its console commands (`consoleCommands`, was `executeCommand()`), and returns lines instead of sending them (`wcsCommand()`, `purgeController()`); `purgeController()` may be a generator waiting with `yield from self.wait(seconds, until)` instead of `time.sleep()`
  - The `view*()`, `grbl*()`, `goto()` wrappers of the application are removed, call `app.mcontrol` instead; `_wcsSet()` is `wcsSet()`
  - bpath: new `Segment.sweep()` and `Segment.sagitta()`; `Path.eulerize()` (broken) and `Path.calcBBox()` are removed, use `split2contours()` and `bbox()`

## 1.0.3
- New features:
  - Voronoi isolation toolpath for imported Gerber copper
  - Driller plugin was merged to Drill plugin
  - Drill plugin can now drill excellon files loaded/imported via main file opening UI
  - grblHAL manual tool change (`$341`, tool policy "Send M6 commands"): on M6 the program waits in the Tool state, jogging and touch off (DRO or `$TPW`) work, Start or Resume continues the program #1602
  - CAM > Replace switch: CAM operations (Cut, Drill, Profile, Pocket, Offset, Trochoidal profile, Scaling, ArcFit, Linearize, FlatPath, DragKnife, Difference, Intersection) delete their source blocks instead of disabling them; islands and tabs are always kept
  - New button that switches wheter blocks should be replaced or disabled after CAM operation #1259
- Improvements:
  - Better undo logic #1259
  - Offset: correct isolation of imported Gerber copper, holes inside outlines are kept like islands
  - Probe camera latency greatly improved
  - Canvas ruler now snaps better to arcs
- Bug fixes:
  - Import without a selection added the file after the footer, which stops the spindle; ArcFit, Linearize, FlatPath, DragKnife, Difference, Center and Scaling put their result before the last block also when there was no footer
  - Drill in center only (the default) emptied blocks of holes (Excellon, DXF points) instead of drilling them
  - Drill in laser mode never fired a GRBL laser (laser mode $32=1): M3 is ignored while G0 is active and M4 has no power at standstill; holes are now G1 M3 pulses
  - Drill at path start drilled a ramped or helical entry many times
  - Offset: toolpaths running over neighbouring shapes or islands, cutting slightly into arcs, open contours with small tools

## 1.0.2
- New features:
  - Gerber file import directly from KiCAD (also pre-generates isolation outline, so select correct endmill before importing!) #1264
  - Excellon drill files (.drl) open and import as blocks of holes for CAM > Drill, one per drill size
  - Upgrade bCNC with one click in the Updates dialog when it was installed with pip #1130
  - Czech, Polish and Ukrainian translations, big update of the other translations
  - Convert files without the GUI: `bCNC --convert in.dxf out.ngc` (DXF, SVG, Gerber, G-code...)
  - G-Code simulator is animated now
  - End mill database (tool table): each end mill has a unique T number (for future T3 M6 tool changes) and is shown everywhere as "[T03] name (3.175mm)"
  - G-Code simulator loads geometry from tool table (only supported: Square End, Ball End and V-cutting); a V-bit has a flat tip of its diameter and widens up to its shank
- Improvements:
  - Offset plugin pockets much better: passes are linked by direct cuts instead of retracts, no uncut material left between passes, arcs are kept
  - Imported some icons from [FreeCAD](https://github.com/FreeCAD/FreeCAD/tree/main/src/Mod/CAM/Gui/Resources)
- Bug fixes:
  - Lots of tiny bugfixes
  - The "<system>" language setting follows the system language again #836
  - Camera crosshair uses the configured camera color again (Cyan by default)
  - Current pyserial is used on Windows (old pinned version only on Windows XP)
  - Safety: after stop or at the end of a job the machine could fall back to G54 and millimeters, so a resumed job cut in the wrong place #1208
  - Safety: with "Automatic GOTO after probing", reset and unlock after a failed probe rapided to machine zero #1216
  - Laser mode: path plugins (drag knife, ...) and DXF import switched the laser off after each path but never on again #1887
  - Driller pecked deeper than the target depth (twice as deep for Excellon files)
  - Drill froze bCNC with a hole distance of 0
  - ArcFit crashed on full circles (e.g. round pads)
  - Autoleveling no longer changes G53 (machine coordinate) moves
  - A g-code line could be skipped after a garbled reply from the controller
  - Crash at startup with some X11 font settings #1315
  - GRBL 0.9: status reports no longer flood the terminal #1250

## 1.0.1
- Improvements:
  - Error reports are sent as GitHub issues #824
- Bug fixes:
  - Profile and pocket: inside/outside on the wrong side, broken profiles of arcs, overcuts of arcs too long, extra or missing segments, island cutting #1198
  - DXF splines and polylines are loaded correctly #1097
  - Huge memory use and freeze on files with very large arcs #1574
  - Driller "Use anchor" drilled the origin, duplicate and missing holes #1301
  - Crash when refreshing the list of serial ports #1297

## 1.0.0
- Breaking changes:
  - Canvas is now using OpenGL [#591](https://github.com/vlachoudis/bCNC/issues/591) Thanks to [koneklaudio](https://github.com/koneklaudio)
- New features:
  - Antialiasing
  - Freely rotating 3D view in realtime
  - G-code cutting simulator (Raspberry Pi support is not ready yet)
  - DragKnife plugin can overcut back into the beginning of closed paths #1987
  - Mesh slicing supports both binary and ASCII PLY files #1558
  - Driller imports KiCad drill files
  - Updates are checked on PyPI
  - Modernized web pendant

## 0.9.16
- Breaking changes:
  - Python3.8 is the lowest supported version. Starting bCNC with any prior version will fail. [#1719](https://github.com/vlachoudis/bCNC/issues/1719)
  - tkinter-gl is now required

## 0.9.15

- New features
  - Python 3 is (mostly) supported now #228
  - 6 axis support #1384
  - Can load SVG files (~only paths without transformations~ improved by tatarize, see
    wiki) #902 #1312
  - Can slice 3D meshes in STL and PLY formats (with minor limitations) #901
  - Can export 3D scan (autolevel probe) data in XYZ format suitable for meshlab poisson
    surface reconstruction
  - Support for helical and ramp cutting #590
  - New style of tabs implemented using "islands" with support for arbitrary shapes and
    pockets #220
  - Interactive value entry is now possible in g-code scripting #1256
  - DRO entry can now handle math formulas like: `sqrt(safe)+1`, `sin(pi**2)` or
    `3.175/2` #789
  - Drag Knife postprocessor and simulator plugin #975
  - Jog digitizer to create drawing by recording points while jogging #929
  - ArcFit plugin can interpolate lots of small segments using one long line/arc #921
  - DrillMark plugin to laser engrave markers for manual drilling #1128
  - More plugins: find center of path, close path, flatten path, scaling, randomize...
  - Start cycle can now be triggered by hardware button connected to arduino #885
- Improvements
  - Restructured UI #1057 and more
  - Better autodetection of serial ports (with device names, ids and without restarting
    bCNC)
  - Disabled blocks are commented-out in exported g-code #767
  - Lots of small improvements and experimental/development features like "trochoidal"
    (see git)
  - Added button to activate GRBL sleep mode (= disable motors) #1099
  - Added button to trigger GRBL door alarm
  - Added button to scan autoleveling margins (to see what will be probed)
  - Added some useful jog buttons
  - Added framework to show help text and images for each plugin #806
- Bug Fixes
  - Proper path direction detection and climb/conventional support #881
  - Proper handling of G91 when moving/rotating g-code #915
- Development and release engineering
  - Created PyPI package for bCNC #964
    - This means bCNC now installs as `pip install bCNC` and launches as
      `python -m bCNC` (see wiki!)
  - Added .bat script to build .exe package of bCNC #437
  - Support for individual motion controllers is now in form of separate plugins #1020
  - Added some basic Travis-CI tests #1117
- New bugs
  - We've hidden few secret bugs in our code as a challenge for you to find and report
    :-)

## 0.9.14

- Currently there is no changelog for 0.9.14 and older releases
- You can still find some info in github issues and history
  https://github.com/vlachoudis/bCNC/commits/master
