#!/usr/bin/env python3

# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

import os
import sys
import getopt

PRGPATH = os.path.abspath(os.path.dirname(__file__))
sys.path.append(PRGPATH)
sys.path.append(os.path.join(PRGPATH, "lib"))

# -----------------------------------------------------------------------------
def usage(rc):
    import Utils
    wrt = sys.stdout.write
    wrt(
        f"{Utils.__prg__} V{Utils.__full_version__} [{Utils.__date__}] "
        + f"{Utils.__platform_fingerprint__}\n"
    )
    wrt(f"{Utils.__author__} <{Utils.__email__}>\n\n")
    wrt("Usage: [options] [filename...]\n")
    wrt("\tThe first G-code, drawing or Gerber file is opened, the others\n"
        "\timported into it; probe and orient files are loaded alongside\n\n")
    wrt("Options:\n")
    wrt("\t-b # | --baud #\t\tSet the baud rate\n")
    wrt("\t-c | --convert IN... OUT\tConvert files without the GUI: open IN,\n"
        "\t\t\t\timport the other INs, save OUT, all in the\n"
        "\t\t\t\tformats their extensions name\n")
    wrt("\t-d\t\t\tEnable developer features\n")
    wrt("\t-D\t\t\tDisable developer features\n")
    wrt("\t-f | --fullscreen\tEnable fullscreen mode\n")
    wrt("\t-g #\t\t\tSet the default geometry\n")
    wrt("\t-h | -? | --help\tThis help page\n")
    wrt("\t-i # | --ini #\t\tAlternative ini file for testing\n")
    wrt("\t-l | --list\t\tList all recently opened files\n")
    wrt("\t-p # | --pendant #\tOpen pendant to specified port\n")
    wrt("\t-P\t\t\tDo not start pendant\n")
    wrt("\t-r | --recent\t\tLoad the most recent file opened\n")
    wrt("\t-R #\t\t\tLoad the recent file matching the argument\n")
    wrt("\t-s # | --serial #\tOpen serial port specified\n")
    wrt("\t-S\t\t\tDo not open serial port\n")
    wrt("\t--run\t\t\tDirectly run the file once loaded\n")
    wrt("\t--swrender\t\tUse software OpenGL rendering\n")
    wrt("\n")
    sys.exit(rc)


# -----------------------------------------------------------------------------
def convert(paths):
    """bCNC --convert IN... OUT, no GUI. Units, digits, header and footer
    come from the ini; Z heights and feeds of imported drawings are the
    defaults, to be redone by the CAM tools; Gerber copper as is, its
    Voronoi isolation disabled.
    Return the exit status."""
    import Utils
    import fileformats
    from CNC import CNC
    from GCode import GCode

    if len(paths) < 2:
        usage(1)
    Utils.loadConfiguration()
    CNC.loadConfig(Utils.config)
    CNC.vars["diameter"] = 0.0  # isolation is CAM, needs a chosen end mill
    gcode = GCode()
    gcode.header = getattr(CNC, "header", "")
    gcode.footer = getattr(CNC, "footer", "")
    try:
        fileformats.convert(gcode, paths[:-1], paths[-1])
    except (fileformats.FormatError, OSError) as e:
        sys.stderr.write(f"bCNC: {e}\n")
        return 1
    return 0


# -----------------------------------------------------------------------------
def main():
    """Run bCNC and report errors from anywhere: startup, runtime or exit"""
    import Utils

    try:
        _main()
    except Exception:
        Utils.addException()

    if Utils.errors and Utils._errorReport:
        Utils.ReportDialog.show()
        # Remember checkbox, but never overwrite ini if config was not loaded
        if Utils.config.sections():
            Utils.saveConfiguration()


# -----------------------------------------------------------------------------
def _main():
    import Utils
    from CNC import CNC

    # Parse arguments
    try:
        optlist, args = getopt.getopt(
            sys.argv[1:],
            "?b:cdDfhi:g:rlR:pPSs:",
            [
                "convert",
                "help",
                "ini=",
                "fullscreen",
                "recent",
                "list",
                "pendant=",
                "serial=",
                "baud=",
                "run",
                "swrender",
            ],
        )
    except getopt.GetoptError:
        usage(1)

    # -r and -l read the recent files: load the config, -i first
    for opt, val in optlist:
        if opt in ("-i", "--ini"):
            Utils.iniUser = val
    Utils.loadConfiguration()

    recent = None
    run = False
    conv = False
    fullscreen = False
    for opt, val in optlist:
        if opt in ("-h", "-?", "--help"):
            usage(0)
        elif opt in ("-i", "--ini"):
            pass  # loaded above
        elif opt == "-d":
            CNC.developer = True
        elif opt == "-D":
            CNC.developer = False
        elif opt in ("-r", "-R", "--recent", "-l", "--list"):
            files = Utils.recentFiles()
            names = [os.path.basename(f) for f in files]
            if opt in ("-r", "--recent"):
                r = 0
            elif opt == "-R":
                stems = [os.path.splitext(n)[0] for n in names]
                r = stems.index(val) if val in stems else (
                    int(val) - 1 if val.isdigit() else None)
            else:
                maxlen = max([10] + [len(n) for n in names])
                sys.stdout.write("Recent files:\n")
                for i, (f, n) in enumerate(zip(files, names)):
                    d = os.path.dirname(f)
                    sys.stdout.write(f"  {i + 1:2d}: {n:<{maxlen}}  {d}\n")
                sys.stdout.write("Select one: ")
                try:
                    r = int(sys.stdin.readline()) - 1
                except ValueError:
                    r = None
            if r is not None and 0 <= r < len(files):
                recent = files[r]

        elif opt in ("-f", "--fullscreen"):
            fullscreen = True

        elif opt == "-p":
            pass  # startPendant()

        elif opt == "-P":
            pass  # stopPendant()

        elif opt == "--pendant":
            pass  # startPendant on port

        elif opt == "--run":
            run = True

        elif opt in ("-c", "--convert"):
            conv = True

        elif opt == "--swrender":
            os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
            if sys.platform == "win32":
                try:
                    import ctypes
                    mesa = ctypes.WinDLL(os.path.join(PRGPATH, "opengl32.dll"), mode=ctypes.RTLD_GLOBAL)
                    # PyOpenGL loads "opengl32" by name, which resolves to
                    # system32 and would not see the Mesa context created by
                    # Tkgl. Point it to the Mesa DLL before OpenGL.GL import.
                    from OpenGL import platform as _glplatform
                    _glplatform.PLATFORM.GL = mesa
                    # Drop the cached wglGetCurrentContext from system32
                    # and re-export platform helpers bound to Mesa.
                    # (CurrentContextIsValid caches the same function.)
                    for k in ("GetCurrentContext", "CurrentContextIsValid"):
                        _glplatform.PLATFORM.__dict__.pop(k, None)
                    _glplatform.PLATFORM.install(vars(_glplatform))
                except (OSError, AttributeError, ImportError) as e:
                    print(f"WARNING: could not load software {PRGPATH}\\opengl32.dll: {e}\n"
                        "You can download MESA build, for example https://github.com/pal1000/mesa-dist-win/releases")

    if conv:
        sys.exit(convert(args))

    import bmain
    import tkExtra
    import Updates
    try:
        import serial
    except ImportError:
        serial = None
        print("testing mode, could not import serial")

    application = bmain.Application(className=Utils.__prg__)

    palette = {"background": application.cget("background")}

    color_count = 0
    custom_color_count = 0
    for color_name in (
        "background",
        "foreground",
        "activeBackground",
        "activeForeground",
        "disabledForeground",
        "highlightBackground",
        "highlightColor",
        "selectBackground",
        "selectForeground",
    ):
        color2 = Utils.getStr("Color", "global." + color_name.lower(), None)
        color_count += 1
        if (color2 is not None) and (color2.strip() != ""):
            palette[color_name] = color2.strip()
            custom_color_count += 1

            if color_count == 0:
                tkExtra.GLOBAL_CONTROL_BACKGROUND = color2
            elif color_count == 1:
                tkExtra.GLOBAL_FONT_COLOR = color2

    if custom_color_count > 0:
        print("Changing palette")
        application.tk_setPalette(**palette)

    if fullscreen:
        application.attributes("-fullscreen", True)

    # Open the files, the recent one first
    if recent:
        args.insert(0, recent)
    application.loadFiles(args)

    if serial is None:
        application.showSerialError()

    if Updates.need2Check():
        application.checkUpdates()

    if run:
        application.run()

    # A plugin, controller or file format that failed to load: report it
    # now, bCNC runs without it
    if Utils.errors and Utils._errorReport:
        application.after_idle(Utils.ReportDialog.show)

    try:
        application.mainloop()
    except KeyboardInterrupt:
        application.quit()

    application.close()
    Utils.saveConfiguration()

if __name__ == "__main__":
	sys.stdout.write("=" * 80 + "\n")
	sys.stdout.write(
		"WARNING: bCNC was recently ported to only support \n"
		+ "python3.8 and newer. OpenGL support is now mandatory.\n"
	)
	sys.stdout.write(
		"Most things seem to work reasonably well.\n"
	)
	sys.stdout.write(
		"Please report any issues to: "
		+ "https://github.com/vlachoudis/bCNC/issues\n"
	)
	sys.stdout.write("=" * 80 + "\n")

	main()
