# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2014-2018 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

import gettext
import glob
import os
import sys
import traceback

prgpath = os.path.abspath(os.path.dirname(__file__))
if getattr(sys, "frozen", False):
    # When being bundled by pyinstaller, paths are different
    print("Running as pyinstaller bundle!", sys.argv[0])
    prgpath = os.path.abspath(os.path.dirname(sys.argv[0]))
localedir = os.path.join(prgpath, "locales")

# Bootstrap: make _() available in builtins before other bCNC modules are imported
# (they use _ at class/definition time), in the system language.
# loadConfiguration() may replace this with a selected language later.
gettext.install("bCNC", localedir)

from tkinter import (
    TclError,
    YES,
    N,
    W,
    E,
    EW,
    X,
    Y,
    BOTH,
    LEFT,
    TOP,
    RIGHT,
    BOTTOM,
    RAISED,
    VERTICAL,
    END,
    DISABLED,
    TkVersion,
    TclVersion,
    BooleanVar,
    Tk,
    Toplevel,
    Button,
    Checkbutton,
    Entry,
    Frame,
    Label,
    Scrollbar,
    Text,
    PhotoImage,
    LabelFrame,
    messagebox,
)
import tkinter.font as tkfont
import re
import configparser

import tkExtra

try:
    import serial
except Exception:
    serial = None

from _version import *  # noqa: F401,F403 (program metadata, used as Utils.__xxx__)


__platform_fingerprint__ = "({} py{}.{}.{})".format(
    sys.platform,
    sys.version_info.major,
    sys.version_info.minor,
    sys.version_info.micro,
)
__title__ = f"{__prg__} {__full_version__} {__platform_fingerprint__}"

iniSystem = os.path.join(prgpath, f"{__prg__}.ini")
# %APPDATA%\bCNC on Windows, ~/.config/bCNC elsewhere
configDir = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~/.config")), __prg__)
iniUser = os.path.join(configDir, f"{__prg__}.ini")
hisFile = os.path.join(configDir, "cmd.log")


def N_(message):
    return message


LANGUAGES = {
    "": "<system>",
    "cs": "Czech",
    "de": "Deutsch",
    "en": "English",
    "es": "Espa\u00f1ol",
    "fr": "Fran\u00e7ais",
    "it": "Italiano",
    "ja": "Japanese",
    "kr": "Korean",
    "nl": "Nederlands",
    "pl": "Polish",
    "pt_BR": "Brazilian - Portuguese",
    "uk": "Ukrainian",
    "ru": "Russian",
    "zh_cn": "Simplified Chinese",
    "zh_tw": "Traditional Chinese",
}

icons = {}
images = {}

class NatDict(dict):
    _split = re.compile(r"(\d+)").split
    _key = lambda text: tuple(int(p) if p.isdigit() else p.lower() for p in reversed(NatDict._split(str(text))))
    def __iter__(self): return iter(sorted(dict.keys(self), key=NatDict._key))
    def keys(self): return list(self)
    def items(self): return [(k, self[k]) for k in self]
    def values(self): return [self[k] for k in self]


config = configparser.ConfigParser(interpolation=None, dict_type=NatDict)
# The default ini as read at the start, an update may replace the file meanwhile
defaults = configparser.ConfigParser(interpolation=None, dict_type=NatDict)
print(
    "new-config", __prg__, config
)  # This is here to debug the fact that config is sometimes instantiated twice
language = ""


# BCNC_UNATTENDED=1 is for tests and AI agents: there is nobody to close the
# dialogs. The messages are printed, the questions answered with No or Cancel.
unattended = bool(os.environ.get("BCNC_UNATTENDED"))


def _printMessage(box):
    title, message, buttons = map(box.options.get, ("title", "message", "type"))
    answer = ("no" if buttons.startswith("yesno") else
              "ok" if buttons == messagebox.OK else "cancel")
    print(f"DIALOG {title}: {message} [{answer}]", file=sys.stderr, flush=True)
    return answer


if unattended:
    # called by showerror(), askyesno() and the others
    messagebox.Message.show = _printMessage


def systemLanguage():
    """The <system> language, from the variables gettext looks at"""
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        if os.environ.get(var):
            return f"<system> {os.environ[var]}"
    return "<system> not set (English)"

_errorReport = True
errors = []
openglInfo = ""
_maxRecent = 10

_FONT_SECTION = "Font"


# -----------------------------------------------------------------------------
def loadIcons():
    global icons
    icons = {}
    for img in glob.glob(f"{prgpath}{os.sep}icons{os.sep}*.png"):
        name, ext = os.path.splitext(os.path.basename(img))
        try:
            icons[name] = PhotoImage(file=img)
            if getBool("CNC", "doublesizeicon"):
                icons[name] = icons[name].zoom(2, 2)
        except TclError as e:
            print(f"Cannot load {img}: {e}")

    # Images
    global images
    images = {}
    for img in glob.glob(f"{prgpath}{os.sep}images{os.sep}*.png"):
        name, ext = os.path.splitext(os.path.basename(img))
        try:
            images[name] = PhotoImage(file=img)
            if getBool("CNC", "doublesizeicon"):
                images[name] = images[name].zoom(2, 2)
        except TclError as e:
            print(f"Cannot load {img}: {e}")


# -----------------------------------------------------------------------------
def delIcons():
    global icons
    if len(icons) > 0:
        for i in icons.values():
            del i
        icons = {}  # needed otherwise it complains on deleting the icons

    global images
    if len(images) > 0:
        for i in images.values():
            del i
        images = {}  # needed otherwise it complains on deleting the icons


# -----------------------------------------------------------------------------
# Load configuration
# -----------------------------------------------------------------------------
def loadConfiguration(systemOnly=False):
    global config, _errorReport, language
    if systemOnly:
        config.read(iniSystem)
    else:
        if not os.path.isdir(configDir):
            # first start with configDir
            os.makedirs(configDir)
            # move in the config files of older versions
            for old, new in ((f"~/.{__prg__}", f"{__prg__}.ini"),
                             (f"~/.{__prg__}.history", "cmd.log")):
                old = os.path.expanduser(old)
                if os.path.exists(old):
                    os.replace(old, os.path.join(configDir, new))
        defaults.read(iniSystem)
        config.read([iniSystem, iniUser])
        _errorReport = getInt("Connection", "errorreport", 1)

        language = getStr(__prg__, "language")
        if language:
            # replace the system language, "en" has no catalog and
            # falls back to the untranslated strings
            gettext.translation(
                __prg__, localedir, languages=[language], fallback=True
            ).install()


# -----------------------------------------------------------------------------
# Save configuration file
# -----------------------------------------------------------------------------
def saveConfiguration():
    global config
    cleanConfiguration()
    config.set(__prg__, "version", __full_version__)
    # without the empty sections
    saved = configparser.ConfigParser(interpolation=None, dict_type=NatDict)
    saved.read_dict({name: items for name, items in config.items() if items})
    f = open(iniUser, "w")
    saved.write(f)
    f.close()
    delIcons()


# ----------------------------------------------------------------------
# Remove items that are the same as in the default ini
# ----------------------------------------------------------------------
def cleanConfiguration():
    def number(value):
        try:
            # the tools save 25 as 25.0 and a switch as 0 or False
            return float({"False": 0, "True": 1}.get(value, value))
        except ValueError:
            return value

    for section in defaults.sections():
        for item, value in defaults.items(section):
            # save a preset (material, ...) named by the user whole, _name.N isn't one
            name = "name." + item.rpartition(".")[2]
            old = defaults.get(section, name, fallback=None)
            if item[0] != "_" and config.get(section, name, fallback=old) != old:
                continue
            new = config.get(section, item, fallback=None)
            if new is not None and number(new) == number(value):
                config.remove_option(section, item)


# -----------------------------------------------------------------------------
# Default of a setting that has none in the default ini
# -----------------------------------------------------------------------------
def setDefault(section, name, value):
    defaults.setdefault(section, {})
    defaults[section].setdefault(name, str(value))


# -----------------------------------------------------------------------------
# add section if it doesn't exist
# -----------------------------------------------------------------------------
def addSection(section):
    global config
    if not config.has_section(section):
        config.add_section(section)


# -----------------------------------------------------------------------------
def getStr(section, name, default=""):
    global config
    try:
        return config.get(section, name)
    except Exception:
        return default


# -----------------------------------------------------------------------------
def getUtf(section, name, default=""):
    global config
    try:
        return config.get(section, name)
    except Exception:
        return default


# -----------------------------------------------------------------------------
def getInt(section, name, default=0):
    global config
    try:
        return int(config.get(section, name))
    except Exception:
        return default


# -----------------------------------------------------------------------------
def getFloat(section, name, default=0.0):
    global config
    try:
        return float(config.get(section, name))
    except Exception:
        return default


# -----------------------------------------------------------------------------
def getBool(section, name, default=False):
    global config
    try:
        return bool(int(config.get(section, name)))
    except Exception:
        return default


# -----------------------------------------------------------------------------
# Return a font from a string
# -----------------------------------------------------------------------------
def makeFont(name, value=None):
    try:
        font = tkfont.Font(name=name, exists=True)
    except TclError:
        font = tkfont.Font(name=name)
        font.delete_font = False
    except AttributeError:
        return None

    if value is None:
        return font

    if isinstance(value, tuple):
        font.configure(family=value[0])
        try:
            font.configure(size=value[1])
        except Exception:
            pass
        try:
            font.configure(weight=value[2])
        except Exception:
            pass
        try:
            font.configure(slant=value[3])
        except Exception:
            pass
    return font


# -----------------------------------------------------------------------------
# Return first existing font directory (system-wide preferred), or None
# -----------------------------------------------------------------------------
def fontDirectory():
    if sys.platform.startswith("win"):
        dirs = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")]
    elif sys.platform == "darwin":
        dirs = ["/Library/Fonts", "/System/Library/Fonts", "~/Library/Fonts"]
    else:  # Linux, *BSD, other unices: XDG system data dirs, then per-user
        xdg = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
        dirs = [os.path.join(d, "fonts") for d in xdg.split(os.pathsep) if d]
        dirs += ["~/.local/share/fonts", "~/.fonts"]
    # skip missing, unreadable and empty dirs (e.g. /usr/local/share/fonts)
    for d in dirs:
        d = os.path.expanduser(d)
        try:
            if os.listdir(d):
                return d
        except OSError:
            pass
    return None


# -----------------------------------------------------------------------------
# Create a font string
# -----------------------------------------------------------------------------
def fontString(font):
    name = str(font[0])
    size = str(font[1])
    if name.find(" ") >= 0:
        s = f"\"{name}\" {size}"
    else:
        s = f"{name} {size}"

    try:
        if font[2] == tkfont.BOLD:
            s += " bold"
    except Exception:
        pass
    try:
        if font[3] == tkfont.ITALIC:
            s += " italic"
    except Exception:
        pass
    return s


# -----------------------------------------------------------------------------
# Get font from configuration
# -----------------------------------------------------------------------------
def getFont(name, default=None):
    try:
        value = config.get(_FONT_SECTION, name)
    except Exception:
        value = None

    if not value:
        font = makeFont(name, default)
        setFont(name, font)
        return font

    if isinstance(value, str):
        value = tuple(value.split(","))

    if isinstance(value, tuple):
        font = makeFont(name, value)
        if font is not None:
            return font
    return value


# -----------------------------------------------------------------------------
# Set font in configuration
# -----------------------------------------------------------------------------
def setFont(name, font):
    if font is None:
        return
    if isinstance(font, str):
        config.set(_FONT_SECTION, name, font)
    elif isinstance(font, tuple):
        config.set(_FONT_SECTION, name, ",".join(map(str, font)))
    else:
        config.set(
            _FONT_SECTION,
            name,
            f"{font.cget('family')},{font.cget('size')},{font.cget('weight')}",
        )


# -----------------------------------------------------------------------------
def setBool(section, name, value):
    global config
    config.set(section, name, str(int(value)))


# -----------------------------------------------------------------------------
def setStr(section, name, value):
    global config
    config.set(section, name, str(value))


# -----------------------------------------------------------------------------
def setUtf(section, name, value):
    global config
    try:
        s = str(value)
    except Exception:
        s = value
    config.set(section, name, s)


setInt = setStr
setFloat = setStr


# -----------------------------------------------------------------------------
# Add Recent
# -----------------------------------------------------------------------------
def addRecent(filename):
    """Move filename to the top of the recent files."""
    filename = os.path.abspath(filename)
    files = [filename] + [f for f in recentFiles() if f != filename]
    if not config.has_section("File"):
        config.add_section("File")
    for i, f in enumerate(files[:_maxRecent]):
        config.set("File", f"recent.{i}", f)


# -----------------------------------------------------------------------------
def recentFiles():
    """The recent files, most recent first."""
    files = []
    for i in range(_maxRecent):
        try:
            files.append(config.get("File", f"recent.{i}"))
        except (configparser.NoSectionError, configparser.NoOptionError):
            break
    return files


# -----------------------------------------------------------------------------
# Return all comports when serial.tools.list_ports is not available!
# -----------------------------------------------------------------------------
def comports(include_links=True):
    locations = ["/dev/ttyACM", "/dev/ttyUSB", "/dev/ttyS", "com"]

    comports = []
    for prefix in locations:
        for i in range(32):
            device = f"{prefix}{i}"
            try:
                os.stat(device)
                comports.append((device, "n/a", "n/a"))
            except OSError:
                pass

            # Detects windows XP serial ports
            try:
                s = serial.Serial(device)
                s.close()
                comports.append((device, "n/a", "n/a"))
            except Exception:
                pass
    return comports


# =============================================================================
def addException():
    global errors
    try:
        typ, val, tb = sys.exc_info()
        traceback.print_exception(typ, val, tb)
        if errors:
            errors.append("")
        exception = traceback.format_exception(typ, val, tb)
        errors.extend(exception)
    except Exception:
        print(sys.exc_info())


# =============================================================================
class CallWrapper:
    """Replaces the tkinter.CallWrapper with extra functionality"""

    def __init__(self, func, subst, widget):
        """Store FUNC, SUBST and WIDGET as members."""
        self.func = func
        self.subst = subst
        self.widget = widget

    # ----------------------------------------------------------------------
    def __call__(self, *args):
        """Apply first function SUBST to arguments, than FUNC."""
        try:
            if self.subst:
                args = self.subst(*args)
            return self.func(*args)
        except SystemExit:  # both
            raise SystemExit(sys.exc_info()[1])
        except KeyboardInterrupt:
            pass
        except Exception:
            addException()


# =============================================================================
# Error message reporting dialog
# =============================================================================
class ReportDialog(Toplevel):
    _shown = False  # avoid re-entry when multiple errors are displayed
    MAXBODY = 6000  # GitHub rejects URLs longer than ~8KB

    def __init__(self, master):
        if ReportDialog._shown:
            return
        ReportDialog._shown = True

        Toplevel.__init__(self, master)
        # Transient of a hidden window would never be shown (freeze)
        if master.winfo_viewable():
            self.transient(master)
        self.title(_("Error Reporting"))

        # Label Frame
        frame = LabelFrame(self, text=_("Report"))
        frame.pack(side=TOP, expand=YES, fill=BOTH)

        Label(
            frame,
            text=_("Review the report below. It will open a pre-filled "
                   "GitHub issue in your web browser."),
            justify=LEFT,
            anchor=W,
        ).pack(side=TOP, fill=X)

        self.text = Text(frame, background=tkExtra.GLOBAL_CONTROL_BACKGROUND)
        self.text.pack(side=LEFT, expand=YES, fill=BOTH)

        sb = Scrollbar(frame, orient=VERTICAL, command=self.text.yview)
        sb.pack(side=RIGHT, fill=Y)
        self.text.config(yscrollcommand=sb.set)

        # Message frame
        frame = Frame(self)
        frame.pack(side=BOTTOM, fill=X)

        self.err = BooleanVar(value=_errorReport)
        Checkbutton(
            frame,
            text=_("Show this dialog on exit after errors"),
            variable=self.err,
        ).pack(side=LEFT)

        Button(frame, text=_("Close"), command=self.close).pack(side=RIGHT)
        Button(frame, text=_("Report on GitHub"),
               command=self.send).pack(side=RIGHT)

        txt = [
            f"Program     : {__prg__}",
            f"Version     : {__full_version__}",
            f"Last Change : {__date__}",
            f"Platform    : {sys.platform}",
            f"Python      : {sys.version}",
            f"TkVersion   : {TkVersion}",
            f"TclVersion  : {TclVersion}",
            f"Language    : {language or systemLanguage()}",
        ]
        if openglInfo:
            txt.extend(openglInfo.splitlines())
        if errors:
            txt.append("\nTraceback:")
            txt.extend(e.rstrip("\n") for e in errors)
        self.text.insert("0.0", "\n".join(txt))

        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", self.close)

        self.wait_visibility()
        self.grab_set()
        self.focus_set()
        self.wait_window()

    # ----------------------------------------------------------------------
    def send(self):
        """Open a pre-filled GitHub issue in the web browser"""
        import webbrowser
        from urllib.parse import urlencode

        report = self.text.get("1.0", END).strip()
        lines = [x for x in report.splitlines() if x.strip()]
        title = lines[-1].strip()[:80] if errors and lines else ""

        if len(report) > self.MAXBODY:
            # Keep system info at the start and the most recent errors
            half = self.MAXBODY // 2
            report = (report[:half] + "\n\n... (truncated) ...\n\n"
                      + report[-half:])
        body = ("### What were you doing when the error occurred:\n\n\n"
                f"### Report:\n```\n{report}\n```\n")

        webbrowser.open(
            __www__ + "/issues/new?"
            + urlencode({"title": "\U0001f916 "+title, "labels": "autoreport", "body": body}),
            new=2,
        )
        self.close()

    # ----------------------------------------------------------------------
    def close(self, event=None):
        global _errorReport
        _errorReport = self.err.get()
        if config.has_section("Connection"):  # not loaded on early crash
            config.set("Connection", "errorreport", str(int(_errorReport)))
        del errors[:]
        ReportDialog._shown = False
        self.destroy()

    # ----------------------------------------------------------------------
    @staticmethod
    def show():
        """Show report even without main window (before start, after exit)"""
        import tkinter

        if unattended:  # printed by addException() already
            return

        root = tkinter._default_root
        if root is not None:
            ReportDialog(root)
            return
        # Own hidden root, otherwise Tk would create an empty visible one
        root = Tk()
        root.withdraw()
        ReportDialog(root)
        root.destroy()
