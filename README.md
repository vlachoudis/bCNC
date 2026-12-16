bCNC
====

## Apple/MacOS warning! We are working on new release and it seems to be broken on Mac, but have no way to test.
## If you use MacOS, please contact us [HERE](https://github.com/vlachoudis/bCNC/issues/591) so we can keep Mac support!

GrblHAL (formerly GRBL) CNC command sender, autoleveler, g-code editor, digitizer, CAM
and swiss army knife for all your CNC needs.

An advanced fully featured g-code sender for grblHAL (formerly GRBL). bCNC is a cross platform program (Windows, Linux, Mac) written in python. The sender is robust and fast able to work nicely with old or slow hardware like [Raspberry Pi](http://www.openbuilds.com/threads/bcnc-and-the-raspberry-pi.3038/) (As it was validated by the GRBL maintainer on heavy testing).

## IMPORTANT! If you have any troubles using bCNC, please read [WIKI](https://github.com/vlachoudis/bCNC/wiki) and [DISCUSS](https://github.com/vlachoudis/bCNC/discussions) it first. Only create new [issues](https://github.com/vlachoudis/bCNC/issues) when you are certain there is a problem with actual bCNC code.

[![CI](https://github.com/vlachoudis/bCNC/actions/workflows/ci.yml/badge.svg)](https://github.com/vlachoudis/bCNC/actions/workflows/ci.yml)
[![CodeFactor](https://www.codefactor.io/repository/github/vlachoudis/bcnc/badge)](https://www.codefactor.io/repository/github/vlachoudis/bcnc)
[![Ask DeepWiki](https://img.shields.io/badge/Ask-DeepWiki-blue)](https://deepwiki.com/vlachoudis/bCNC)

All pull requests that do change GUI should have attached screenshots of GUI before and after the changes.
Please note that all pull requests should pass the GitHub Actions CI build in order to get merged.
Most pull requests should also pass CodeFactor checks if there is not good reason for failure.
Before making pull request, please test your code on python3.

![bCNC screenshot](https://raw.githubusercontent.com/vlachoudis/bCNC/doc/Screenshots/bCNC.png)

# Installation (using pip = recommended!)

This is a short overview of the installation process, for more details see the ![bCNC installation](https://github.com/vlachoudis/bCNC/wiki/Installation) wiki page.

This is how you install (or upgrade) bCNC along with all required packages.
You can use any of these commands (you need only one):

    pip install --upgrade bCNC
    pip install --upgrade git+https://github.com/vlachoudis/bCNC
    pip install . #in git directory
    python -m pip install --upgrade bCNC

On newer Linux distributions (e.g. Ubuntu 24.04+, Debian 12+) pip refuses to install
into the system Python ("externally-managed-environment"). Use pipx instead,
which installs bCNC into its own virtual environment:

    pipx install bCNC

and then launch it with the `bCNC` command (not `python -m bCNC`).

This is how you launch bCNC:

    python -m bCNC

Only problem with this approach is that it might not install Tkinter in some cases.
So please keep that in mind and make sure it's installed in case of problems.

If you run the `python -m bCNC` command in root directory of this git repository it will launch the git version.
Every developer should always use this to launch bCNC to ensure that his/her code will work after packaging.

PyPI project: https://pypi.org/project/bCNC/

# Installation (manual)
You will need the following packages to run bCNC
- tkinter the graphical toolkit for python
  Depending your python/OS it can either be already installed,
  or under the names tkinter, python3-tkinter, python-tk
- pyserial or under the name python-serial, python-pyserial
- numpy
- Pillow (PIL)
- tkinter-gl and PyOpenGL — required for the OpenGL 3D canvas
- pyglm
- Optionally:
- opencv-python: for webcam/camera overlay and web pendant streaming
  (on 32-bit ARM / Raspberry Pi use the distro package instead)
- scipy: for 100 times faster 3D mesh slicing

Expand the directory or download it from github
and run the bCNC command

# Installation (Linux package maintainers)
- Copy `bCNC` subdirectory of this repo to `/usr/lib/python3.x/site-packages/`
- Launch using `python -m bCNC` or install bCNC.sh to /usr/bin
- Alternatively you can fetch the bCNC Python package using pip when building Linux package
  - refer to your distro, eg.: https://wiki.archlinux.org/index.php/Python_package_guidelines
  - Py2deb to build Debian package from Python package: https://pypi.org/project/py2deb/

# Installation (Compile to Windows .exe)

Note that you might probably find some precompiled .exe files on github "releases" page:
https://github.com/vlachoudis/bCNC/releases
But they might not be up to date.

This is basic example of how to compile bCNC to .exe file.
(given that you have working bCNC in the first place, eg. using `pip install bCNC`).
Go to the directory where is your bCNC installed and do the following:

    pip install pyinstaller
    set PYTHONPATH=.
    pyinstaller --onefile --distpath . --hidden-import tkinter --collect-submodules fileformats --collect-submodules controllers --collect-submodules plugins --collect-all tkinter_gl --paths .;lib --icon bCNC.ico --name bCNC __main__.py

The modules of `fileformats`, `controllers` and `plugins` are found when bCNC runs,
so PyInstaller has to be told to collect them; `PYTHONPATH=.` lets it
import the packages to list their modules. `tkinter_gl` keeps its Tk
extension as data, collected with it. The executable reads the icons,
translations, shaders and `bCNC.ini` from its own directory, so it has
to stay in the bCNC directory.

This will take a minute or two. But in the end it should create `bCNC.exe`.
Also note that there is `make-exe.bat` file which will do just that for you.
This will also create rather large "build" subdirectory.
That is solely for caching purposes and you should delete it before redistributing!

If you are going to report bugs in .exe version of bCNC,
please check first if that bug occurs even when running directly in python (without .exe build).

# IMPORTANT! Motion controller configuration
- We strongly recommend you to use 32b microcontroller with FluidNC https://github.com/bdring/FluidNC http://wiki.fluidnc.com firmware for the new machine builds.
- In case you are using grblHAL https://github.com/grblHAL (Original GRBL firmware is still supported, but it is currently reaching the end-of-life due to limitations of 8b microcontrollers)
- GRBL should be configured to use **MPos** rather than **Wpos**. This means that `$10=` should be set to odd number. As of GRBL 1.1 we recommend setting `$10=3`. If you have troubles communicating with your machine, you can try to set failsafe value `$10=1`.
- CADs, bCNC and GRBL all work in millimeters by default. Make sure that `$13=0` is set in GRBL, if you experience strange behavior. (unless you've configured your CAD and bCNC to use inches)
- Before filing bug please make sure you use latest stable official release of GRBL. Older and unofficial releases might work, but we frequently see cases where they don't. So please upgrade firmware in your Arduinos to reasonably recent version if you can.
- Also read about all possible GRBL settings and make sure your setup is correct: https://github.com/gnea/grbl/wiki/Grbl-v1.1-Configuration
- GrblHAL also has "Compatibility level" settings which have to be correctly configured during firmware compilation: https://github.com/grblHAL/core/wiki/Compatibility-level

# Configuration
You can modify most of the parameters from the "CAM -> Config/Controller" page.
You can also enable (up to) 6-axis mode in Config section,
but bCNC restart is required for changes to take place.
Only the changes/differences from the default configuration
file will be saved in your home directory ${HOME}/.bCNC  or ~/.bCNC

The default configuration is stored on bCNC.ini in the
installation directory.

*PLEASE DO NOT CHANGE THIS FILE, IT'S GOING TO BE OVERWRITTEN ON EACH UPGRADE OF BCNC*

# Opening files from the command line
`bCNC FILE...` opens the first G-code, drawing, Gerber or Excellon file and
imports the others into it, as File > Import; probe and orient files are
loaded alongside it, in any order.

    bCNC board-Edge_Cuts.gm1 board-PTH.drl board.probe

# Command line conversion
`bCNC --convert IN... OUT` converts files without starting the GUI:
the first input is opened, the others are imported before its footer, and the
result is saved, each in the format its extension names. Units, header
and footer come from your configuration. Z heights and feeds of imported
drawings are defaults for the CAM tools to redo, and Gerber copper gets no
isolation path, as that needs a chosen end mill.

    bCNC --convert drawing.dxf drawing.ngc
    bCNC --convert board-Edge_Cuts.gm1 board-F_Cu.gtl board-PTH.drl board.ngc
    bCNC -i other.ini --convert part.svg part.ngc

# Features:
- simple and intuitive interface for small screens
- 3-axis and 6-axis GUI modes
- import/export **g-code**, **bgcode**, **dxf**, **svg**, **gerber** and **excellon** files
- converting files from the command line, without the GUI
- 3D mesh slicing **stl** and **ply** files
- Voronoi based isolation routing for PCB copper layer
- fast g-code sender (works nicely on RPi and old hardware)
- workspace configuration (G54..G59 commands)
- user configurable buttons
- g-code **function evaluation** with run time expansion
- feed override during the running for fine tuning
- Easy probing:
  - simple probing
  - center finder with a probing ring
  - **auto leveling**, Z-probing and auto leveling by altering the g-code during
    sending (or permanently autoleveling the g-code file).
  - height color map display
  - create g-code by jogging and recording points (can even use camera for this)
  - **manual tool change** expansion and automatic tool length probing
  - **canned cycles** expansion
- Various Tools:
  - user configurable database of materials, endmills, stock
  - properties database of materials, stock, end mills etc..
  - basic **CAM** features (profiling, pocketing, drilling, flat/helical/ramp cutting, thread milling, cutout tabs, drag knife)
  - User g-code plugins:
    - bowl generator
    - finger joint box generator
    - simple spur gear generator
    - spirograph generator
    - surface flatten
    - play melody from MIDI file using stepper motor frequency
    - ...
- G-Code editor and display
    - graphical display of the g-code, and workspace
    - graphically moving and editing g-code
    - reordering code and **rapid motion optimization**
    - moving, rotating, mirroring the g-code
- Web pendant to be used via smart phones

# Tested controllers

Firmwares tested on real hardware against the bCNC sender (streaming, feed
hold/resume, stop, errors, overrides, check mode, reconnect).

| Tier | Firmware | Version | MCU | Controller plugin | Config | bCNC commit | Limitations |
|---|---|---|---|---|---|---|---|
| 🥇 | grblHAL | 1.1f (build 20261204) | ESP32 | GRBL1 | axes: 3, 6 | 15431eb5 | Soft limits only after homing |
| 🥇 | GRBL | 1.1h (20190825) | ATmega328P (Arduino Nano) | GRBL1 | axes: 3 | 15431eb5 | |
| 🥈 | Grbl_Esp32 | 1.3a (20211103) | ESP32 | GRBL1 | axes: 6, radio off | 15431eb5 | No Bf report |
| 🥈 | GRBL | 0.9j (20160726) | ATmega2560 (Arduino Mega) | GRBL0 | axes: 3 | 15431eb5 | No realtime overrides (bCNC scales F), `$N` in a job refused |
| 🥉 | µCNC | 1.17.3 | ATmega2560 (RAMPS 1.4) | GRBL1 | axes: 3, 6 | 15431eb5 | ~5 s delay on resume, `$N` writes corrupt its EEPROM, M30 ends in Alarm |
| 🥉 | FluidNC | 4.1.1 | ESP32 | GRBL1 | axes: 6, WiFi off | 15431eb5 | Ov and WCO reported late (overrides settle slowly, DRO lags 1-4 s after zeroing) |
| 🥉 | RabbitGRBL | 1.6.2 (20260322) | ESP32 | GRBL1 | axes: 4 | 15431eb5 | Version not detected (select GRBL1), no `$13` |
| 🥉 | MKS DLC32 (Grbl_Esp32 fork) | V2.1.0_H24_20220511 | ESP32 | GRBL1 | radio off | 15431eb5 | Ignores input ~3 s after reset, unlocks itself after reset |
| 🥉 | Marlin | bugfix-2.1.x | ATmega2560 (Arduino Mega) | MARLIN | | 15431eb5 | Stop during an arc finishes the arc |
| 🥉 | µCNC | 1.17.3 | ESP32 | GRBL1 | axes: 3 | 22b00579 | Partly tested; boot log hides the version (select GRBL1) |
| ❓ | Smoothieware | ? | ? | SMOOTHIE | ? | long time no test | looking for testers (or HW donation)  |
| ❓ | G2Core | ? | ? | G2Core | ? | long time no test | looking for testers (or HW donation) |
| ❓ | RepRapFW | ? | ? | RepRapFW | ? | never tested | looking for testers (or HW donation) |
| ❌ | LinuxCNC | | | | | Not implemented | Not supported |
| ❌ | Klipper | | | | | Not implemented | Not supported |

# Debugging
You can log serial communication by changing the port to something like:

    spy:///dev/ttyUSB0?file=serial_log.txt&raw
    spy://COM1?file=serial_log.txt&raw

If a file isn't specified, the log is written to stderr.
The 'raw' option outputs the data directly, instead of creating a hex dump.
Further documentation is available at: https://pyserial.readthedocs.io/en/latest/url_handlers.html#spy

# Disclaimer
  The software is made available "AS IS". It seems quite stable, but it is in
  an early stage of development.  Hence there should be plenty of bugs not yet
  spotted. Please use/try it with care, I don't want to be liable if it causes
  any damage :)

# See also
  - G-code simulators that you can use to independently cross-check g-code generated by bCNC or verify any g-code files in case you have troubles running them.
    - https://harvie.github.io/cnc-simulator ([github](https://github.com/Harvie/cnc-simulator))
    - https://camotics.org
    - https://freecad.org
