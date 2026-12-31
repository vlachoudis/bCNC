# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2014-2019 @vlachoudis Vasilis Vlachoudis <vvlachoudis@gmail.com>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

import itertools
import time
from tkinter import (
    TclError,
    YES,
    W,
    NSEW,
    X,
    Y,
    BOTH,
    LEFT,
    TOP,
    RIGHT,
    VERTICAL,
    WORD,
    END,
    NORMAL,
    DISABLED,
    ACTIVE,
    BooleanVar,
    StringVar,
    Button,
    Frame,
    Label,
    Menu,
    Scrollbar,
    Text,
    PanedWindow,
    messagebox,
)

import bFileDialog
import CNCRibbon
import plugins
import Ribbon
import tkExtra
import Unicode
import Utils
from discover import submodules
from CNC import CNC
from Utils import N_

__author__ = "Vasilis Vlachoudis"
__email__ = "Vasilis.Vlachoudis@cern.ch"

_EXE_FONT = ("Helvetica", 12, "bold")


# =============================================================================
class InPlaceText(tkExtra.InPlaceText):
    def defaultBinds(self):
        tkExtra.InPlaceText.defaultBinds(self)
        self.edit.bind("<Escape>", self.ok)


# =============================================================================
# Tools Base class
# =============================================================================
class _Base:
    def __init__(self, master, name=None):
        self.master = master
        self.name = name
        self.icon = None
        self.plugin = False
        self.variables = []  # name, type, default, label
        self.values = {}  # database of values
        self.listdb = {}  # lists database
        # per-variable extra options for "file"/"output" dialogs
        # e.g. {"FontFile": {"initialdir": ..., "filetypes": [...]}}
        self.fileoptions = {}
        self.current = None  # currently editing index
        self.n = 0
        self.buttons = []

    # ----------------------------------------------------------------------
    def __setitem__(self, name, value):
        if self.current is None:
            self.values[name] = value
        else:
            self.values["%s.%d" % (name, self.current)] = value

    # ----------------------------------------------------------------------
    def __getitem__(self, name):
        if self.current is None:
            return self.values.get(name, "")
        else:
            return self.values.get("%s.%d" % (name, self.current), "")

    # ----------------------------------------------------------------------
    # Return a sorted list of all names
    # ----------------------------------------------------------------------
    def names(self):
        lst = []
        for i in range(1000):
            key = "name.%d" % (i)
            value = self.values.get(key)
            if value is None:
                break
            lst.append(value)
        lst.sort()
        return lst

    # ----------------------------------------------------------------------
    # Selection list: items are stored by their key, displayed by label
    # ----------------------------------------------------------------------
    def items(self):
        """[(key, label)] of the selection list"""
        return [(x, x) for x in self.names()]

    def label(self, key=None):
        """Label of key, or of the current item"""
        return self["name"] if key is None else key

    def _db(self, n):
        """Database a "db" variable selects from"""
        return self if n == "name" else self.master[n]

    # ----------------------------------------------------------------------
    def _get(self, key, t, default):
        if t in ("float", "mm"):
            return Utils.getFloat(self.name, key, default)
        elif t == "int":
            return Utils.getInt(self.name, key, default)
        elif t == "bool":
            return Utils.getInt(self.name, key, default)
        else:
            return Utils.getStr(self.name, key, default)

    # ----------------------------------------------------------------------
    # Override with execute command
    # ----------------------------------------------------------------------
    def execute(self, app):
        pass

    # ----------------------------------------------------------------------
    # Whether right-click may clear this color entry to blank
    # ----------------------------------------------------------------------
    def colorAllowClear(self, name):
        return False

    # ----------------------------------------------------------------------
    # Update variables after edit command
    # ----------------------------------------------------------------------
    def update(self):
        return False

    # ----------------------------------------------------------------------
    def event_generate(self, msg, **kwargs):
        self.master.listbox.event_generate(msg, **kwargs)

    # ----------------------------------------------------------------------
    def beforeChange(self, app):
        pass

    # ----------------------------------------------------------------------
    def populate(self):
        self.master.listbox.delete(0, END)
        for var in self.variables:
            n, t, d, lp = var[:4]
            if t == "sep":  # visual separator, optionally labelled
                lb = self.master.listbox
                line = "─" * 40
                lb.insert(END, (f"── {lp} {line}" if lp else line, line))
                lb.itemconfig(END, fg="gray55", selectforeground="gray55")
                continue
            value = self[n]
            if t == "db":
                db = self._db(n)
                value = db.label(None if db is self else value)
            elif t == "bool":
                if value:
                    value = Unicode.BALLOT_BOX_WITH_X
                else:
                    value = Unicode.BALLOT_BOX
            elif t == "mm" and self.master.inches:
                try:
                    value /= 25.4
                    value = round(value, self.master.digits)
                except Exception:
                    value = ""
            elif t == "float":
                try:
                    value = round(value, self.master.digits)
                except Exception:
                    value = ""
            self.master.listbox.insert(END, (lp, value))

            if t == "color":
                try:
                    self.master.listbox.listbox(1).itemconfig(
                        END, background=value)
                except TclError:
                    pass

        # Load help
        varhelp = ""
        if hasattr(self, "help") and self.help is not None:
            varhelp += self.help

        varhelpheader = True
        for var in self.variables:
            if len(var) > 4:
                if varhelpheader:
                    varhelp += "\n=== Module options ===\n\n"
                    varhelpheader = False
                varhelp += (
                    "* " + var[0].upper() + ": "
                    + var[3] + "\n" + var[4] + "\n\n"
                )

        self.master.widget["paned"].remove(self.master.widget["toolHelpFrame"])
        self.master.widget["toolHelp"].config(state=NORMAL)
        self.master.widget["toolHelp"].delete(1.0, END)
        if len(varhelp) > 0:
            for line in varhelp.splitlines():
                if (len(line) > 0
                        and line[0] == "#"
                        and line[1:] in Utils.images.keys()):
                    self.master.widget["toolHelp"].image_create(
                        END, image=Utils.images[line[1:]]
                    )
                    self.master.widget["toolHelp"].insert(END, "\n")
                else:
                    self.master.widget["toolHelp"].insert(END, line + "\n")
            self.master.widget["paned"].add(self.master.widget[
                "toolHelpFrame"])
        self.master.widget["toolHelp"].config(state=DISABLED)

    # ----------------------------------------------------------------------
    def _sendReturn(self, active):
        self.master.listbox.selection_clear(0, END)
        self.master.listbox.selection_set(active)
        self.master.listbox.activate(active)
        self.master.listbox.see(active)
        n, t, d, lp = self.variables[active][:4]
        if t == "bool":
            return  # Forbid changing value of bool
        self.master.listbox.event_generate("<Return>")

    # ----------------------------------------------------------------------
    def _editPrev(self):
        active = self.master.listbox.index(ACTIVE) - 1
        if active < 0:
            return
        self._sendReturn(active)

    # ----------------------------------------------------------------------
    def _editNext(self):
        active = self.master.listbox.index(ACTIVE) + 1
        if active >= self.master.listbox.size():
            return
        self._sendReturn(active)

    # ----------------------------------------------------------------------
    # Make current "name" from the database
    # ----------------------------------------------------------------------
    def makeCurrent(self, name):
        if not name:
            return
        # special handling
        for i in range(1000):
            if name == self.values.get("name.%d" % (i)):
                self.current = i
                self.update()
                return True
        return False

    # ----------------------------------------------------------------------
    # Edit tool listbox
    # ----------------------------------------------------------------------
    def edit(self, event=None, rename=False):
        lb = self.master.listbox.listbox(1)
        if event is None or event.type == "2":
            keyboard = True
        else:
            keyboard = False
        if keyboard:
            # keyboard event
            active = lb.index(ACTIVE)
        else:
            active = lb.nearest(event.y)
            self.master.listbox.activate(active)

        ypos = lb.yview()[0]  # remember y position
        save = lb.get(ACTIVE)

        n, t, d, lp = self.variables[active][:4]
        if t == "sep":
            return

        if t == "int":
            edit = tkExtra.InPlaceInteger(lb)
        elif t in ("float", "mm"):
            edit = tkExtra.InPlaceFloat(lb)
        elif t == "bool":
            edit = None
            value = int(lb.get(active) == Unicode.BALLOT_BOX)
            if value:
                lb.set(active, Unicode.BALLOT_BOX_WITH_X)
            else:
                lb.set(active, Unicode.BALLOT_BOX)
        elif t == "list":
            edit = tkExtra.InPlaceList(lb, values=self.listdb[n])
        elif t == "db":
            db = self._db(n)
            if db is self and rename:
                edit = tkExtra.InPlaceEdit(lb, value=self["name"])
            else:
                items = db.items()
                if db is not self:  # reference to another database
                    items.insert(0, ("", ""))
                edit = tkExtra.InPlaceList(
                    lb, values=[label for key, label in items])
        elif t == "text":
            edit = InPlaceText(lb)
        elif "," in t:
            choices = [""]
            choices.extend(t.split(","))
            edit = tkExtra.InPlaceList(lb, values=choices)
        elif t in ("file", "output"):
            edit = tkExtra.InPlaceFile(
                lb, save=(t == "output"), filedialog=bFileDialog,
                **self.fileoptions.get(n, {}))
        elif t == "color":
            edit = tkExtra.InPlaceColor(lb)
            if edit.value is not None:
                try:
                    lb.itemconfig(ACTIVE, background=edit.value)
                except TclError:
                    pass
        else:
            edit = tkExtra.InPlaceEdit(lb)

        if edit is not None:
            value = edit.value
            if value is None:
                return

        if value == save:
            if edit.lastkey == "Up":
                self._editPrev()
            elif edit.lastkey in ("Return", "KP_Enter", "Down"):
                self._editNext()
            return

        if t == "int":
            try:
                value = int(value)
            except ValueError:
                value = ""
        elif t in ("float", "mm"):
            try:
                value = float(value)
                if t == "mm" and self.master.inches:
                    value *= 25.4
            except ValueError:
                value = ""
        elif t == "db" and not rename:
            value = {label: key for key, label in items}.get(value, value)

        if t == "db" and self._db(n) is self and not rename:
            if self.makeCurrent(value):
                self.populate()
        else:
            self[n] = value
            if self.update() or rename:
                self.populate()

        self.master.listbox.selection_set(active)
        self.master.listbox.activate(active)
        self.master.listbox.yview_moveto(ypos)
        if edit is not None and not rename:
            if edit.lastkey == "Up":
                self._editPrev()
            elif edit.lastkey in ("Return", "KP_Enter", "Down") and active > 0:
                self._editNext()

    # =========================================================================
    # Additional persistence class for config
    # =========================================================================
    # class _Config:
    # ----------------------------------------------------------------------
    # Load from a configuration file
    # ----------------------------------------------------------------------
    def load(self):
        # Load lists
        lists = []
        for var in self.variables:
            n, t, d, lp = var[:4]
            if t == "list":
                lists.append(n)
        if lists:
            for p in lists:
                self.listdb[p] = []
                for i in range(1000):
                    key = "_%s.%d" % (p, i)
                    value = Utils.getStr(self.name, key).strip()
                    if value:
                        self.listdb[p].append(value)
                    else:
                        break

        # Check if there is a current
        try:
            self.current = int(Utils.config.get(self.name, "current"))
        except Exception:
            self.current = None

        # Load values
        if self.current is not None:
            self.n = self._get("n", "int", 0)
            for i in range(self.n):
                key = "name.%d" % (i)
                self.values[key] = Utils.getStr(self.name, key)
                for var in self.variables:
                    n, t, d, lp = var[:4]
                    key = "%s.%d" % (n, i)
                    self.values[key] = self._get(key, t, d)
        else:
            for var in self.variables:
                n, t, d, lp = var[:4]
                self.values[n] = self._get(n, t, d)
        self.update()

    # ----------------------------------------------------------------------
    # Save to a configuration file
    # ----------------------------------------------------------------------
    def save(self):
        # if section do not exist add it
        Utils.addSection(self.name)

        if self.listdb:
            for name, lst in self.listdb.items():
                for i, value in enumerate(lst):
                    Utils.setStr(self.name, "_%s.%d" % (name, i), value)

        # Save values
        if self.current is not None:
            Utils.setStr(self.name, "current", str(self.current))
            Utils.setStr(self.name, "n", str(self.n))

            for i in range(self.n):
                key = "name.%d" % (i)
                value = self.values.get(key)
                if value is None:
                    break
                Utils.setStr(self.name, key, value)

                for var in self.variables:
                    n, t, d, lp = var[:4]
                    if t == "sep" or (
                            t == "db" and n != "name" and self._db(n) is self):
                        continue  # separator/selection row, nothing to store
                    key = "%s.%d" % (n, i)
                    Utils.setDefault(self.name, key, d)
                    Utils.setStr(self.name, key, str(self.values.get(key, d)))
        else:
            for var in self.variables:
                n, t, d, lp = var[:4]
                if t == "sep":
                    continue
                val = self.values.get(n, d)
                Utils.setDefault(self.name, n, d)
                Utils.setStr(self.name, n, str(val))

    # ----------------------------------------------------------------------
    def fromMm(self, name, default=0.0):
        try:
            return self.master.fromMm(float(self[name]))
        except ValueError:
            return default


# =============================================================================
# Base class of all databases
# =============================================================================
class DataBase(_Base):
    def __init__(self, master, name):
        _Base.__init__(self, master, name)
        self.buttons = ["add", "delete", "clone", "rename"]

    # ----------------------------------------------------------------------
    # Add a new item
    # ----------------------------------------------------------------------
    def add(self, rename=True):
        self.current = self.n
        for var in self.variables:  # start from the defaults
            self.values.setdefault("%s.%d" % (var[0], self.n), var[2])
        self.values["name.%d" % (self.n)] = "%s %02d" % (self.name, self.n + 1)
        self.n += 1
        self.populate()
        if rename:
            self.rename()

    # ----------------------------------------------------------------------
    # Delete selected item
    # ----------------------------------------------------------------------
    def delete(self):
        if self.n == 0:
            return
        for var in self.variables:
            n, t, d, lp = var[:4]
            for i in range(self.current, self.n):
                try:
                    self.values["%s.%d" % (n, i)] = self.values[
                        "%s.%d" % (n, i + 1)]
                except KeyError:
                    try:
                        del self.values["%s.%d" % (n, i)]
                    except KeyError:
                        pass

        self.n -= 1
        if self.current >= self.n:
            self.current = self.n - 1
        self.populate()

    # ----------------------------------------------------------------------
    # Clone selected item
    # ----------------------------------------------------------------------
    def clone(self):
        if self.n == 0:
            return
        for var in self.variables:
            n, t, d, lp = var[:4]
            try:
                if n == "name":
                    self.values["%s.%d" % (n, self.n)] = (
                        self.values["%s.%d" % (n, self.current)] + " clone"
                    )
                else:
                    self.values["%s.%d" % (n, self.n)] = self.values[
                        "%s.%d" % (n, self.current)
                    ]
            except KeyError:
                pass
        self.n += 1
        self.current = self.n - 1
        self.populate()

    # ----------------------------------------------------------------------
    # Rename current item
    # ----------------------------------------------------------------------
    def rename(self):
        self.master.listbox.selection_clear(0, END)
        self.master.listbox.selection_set(0)
        self.master.listbox.activate(0)
        self.master.listbox.see(0)
        self.edit(None, True)


# =============================================================================
class Plugin(DataBase):
    def __init__(self, master, name):
        DataBase.__init__(self, master, name)
        self.plugin = True
        self.group = "Macros"
        self.oneshot = False
        self.order = 1000  # ribbon position within group (lower = earlier)
        self.help = None

    # ----------------------------------------------------------------------
    # Insert the blocks generated from the source blocks, retire the sources
    # (delete or disable, see GCode.replaceBlocks) and select the result
    # ----------------------------------------------------------------------
    def replaceBlocks(self, app, sources, blocks, msg, pos=None):
        newblocks = app.gcode.replaceBlocks(sources, blocks, msg, pos)
        app.editor.fill()
        if newblocks:
            app.editor.selectBlocks(newblocks)
        app.draw()


# -----------------------------------------------------------------------------
# Run apply_fn(gcode, items, ...) on the editor selection with busy/redraw.
# apply_fn may return an error string, or None/falsy on success.
# -----------------------------------------------------------------------------
def run_on_selection(app, apply_fn, *args, **kwargs):
    return app.executeOnSelection(
        True,
        lambda items, *a: apply_fn(app.gcode, items, *a, **kwargs),
        *args,
    )


# =============================================================================
# Generic ini configuration
# =============================================================================
class Ini(_Base):
    def __init__(self, master, name, vartype, include=(), ignore=()):
        _Base.__init__(self, master)
        self.name = name

        # detect variables from ini file
        for name, value in Utils.config.items(self.name):
            if name in ignore:
                continue
            self.variables.append((name, vartype, value, name))


# -----------------------------------------------------------------------------
class Font(Ini):
    def __init__(self, master):
        Ini.__init__(self, master, "Font", "str")


# -----------------------------------------------------------------------------
class Color(_Base):
    """Canvas display colors (Config → Colors / canvas toolbar)."""

    def __init__(self, master):
        _Base.__init__(self, master, "Color")
        self.icon = "color"
        self.help = _(
            "Canvas and simulator display colors.\n"
            "Click a color cell to pick a color.\n"
            "Right-click clears blankable colors (e.g. rapid moves).\n"
            "Execute restores default colors."
        )
        # Import here to avoid circular import at module load
        import CNCCanvas

        self._cc = CNCCanvas
        self.variables = [
            (key, "color", getattr(CNCCanvas, "DEFAULT_" + info["color"]),
             _(info["description"]))
            for key, info in CNCCanvas.customColors.items()
        ] + [
            (key, "float", getattr(CNCCanvas, "DEFAULT_" + info["size"]),
             _(info["description"]))
            for key, info in CNCCanvas.customSizes.items()
        ]
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def colorAllowClear(self, name):
        return self._cc.customColors.get(name, {}).get("canBeBlank", False)

    # ----------------------------------------------------------------------
    def _apply(self, app=None):
        for key, info in self._cc.customColors.items():
            value = self[key]
            if value == "" and not info.get("canBeBlank"):
                value = getattr(self._cc, "DEFAULT_" + info["color"])
                self[key] = value
            setattr(self._cc, info["color"], value)
        for key, info in self._cc.customSizes.items():
            setattr(self._cc, info["size"], float(self[key] or 0))
        if app is None and self.master.listbox is not None:
            app = self.master.listbox.winfo_toplevel()
        if app is not None and getattr(app, "canvasFrame", None) is not None:
            app.canvasFrame.canvas.queueDraw()

    # ----------------------------------------------------------------------
    def update(self):
        self._apply()
        return False

    # ----------------------------------------------------------------------
    def execute(self, app):
        for key, info in self._cc.customColors.items():
            self[key] = getattr(self._cc, "DEFAULT_" + info["color"])
        for key, info in self._cc.customSizes.items():
            self[key] = getattr(self._cc, "DEFAULT_" + info["size"])
        self.populate()
        self._apply(app)
        self.save()


# -----------------------------------------------------------------------------
class Events(Ini):
    def __init__(self, master):
        Ini.__init__(self, master, "Events", "str")


# -----------------------------------------------------------------------------
class Shortcut(_Base):
    def __init__(self, master):
        _Base.__init__(self, master, "Shortcut")
        self.variables = [
            ("F1", "str", "help", _("F1")),
            ("F2", "str", "edit", _("F2")),
            ("F3", "str", "XY", _("F3")),
            ("F4", "str", "ISO1", _("F4")),
            ("F5", "str", "ISO2", _("F5")),
            ("F6", "str", "ISO3", _("F6")),
            ("F7", "str", "", _("F7")),
            ("F8", "str", "", _("F8")),
            ("F9", "str", "", _("F9")),
            ("F10", "str", "", _("F10")),
            ("F11", "str", "", _("F11")),
            ("F12", "str", "", _("F12")),
            ("Shift-F1", "str", "", _("Shift-") + _("F1")),
            ("Shift-F2", "str", "", _("Shift-") + _("F2")),
            ("Shift-F3", "str", "", _("Shift-") + _("F3")),
            ("Shift-F4", "str", "", _("Shift-") + _("F4")),
            ("Shift-F5", "str", "", _("Shift-") + _("F5")),
            ("Shift-F6", "str", "", _("Shift-") + _("F6")),
            ("Shift-F7", "str", "", _("Shift-") + _("F7")),
            ("Shift-F8", "str", "", _("Shift-") + _("F8")),
            ("Shift-F9", "str", "", _("Shift-") + _("F9")),
            ("Shift-F10", "str", "", _("Shift-") + _("F10")),
            ("Shift-F11", "str", "", _("Shift-") + _("F11")),
            ("Shift-F12", "str", "", _("Shift-") + _("F12")),
            ("Control-F1", "str", "", _("Control-") + _("F1")),
            ("Control-F2", "str", "", _("Control-") + _("F2")),
            ("Control-F3", "str", "", _("Control-") + _("F3")),
            ("Control-F4", "str", "", _("Control-") + _("F4")),
            ("Control-F5", "str", "", _("Control-") + _("F5")),
            ("Control-F6", "str", "", _("Control-") + _("F6")),
            ("Control-F7", "str", "", _("Control-") + _("F7")),
            ("Control-F8", "str", "", _("Control-") + _("F8")),
            ("Control-F9", "str", "", _("Control-") + _("F9")),
            ("Control-F10", "str", "", _("Control-") + _("F10")),
            ("Control-F11", "str", "", _("Control-") + _("F11")),
            ("Control-F12", "str", "", _("Control-") + _("F12")),
        ]
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    def execute(self, app):
        self.save()
        app.loadShortcuts()


# -----------------------------------------------------------------------------
class Camera(_Base):
    def __init__(self, master):
        _Base.__init__(self, master, "Camera")
        self.variables = [
            ("aligncam", "int", 0, _("Align Camera")),
            ("aligncam_width", "int", 0, _("Align Camera Width")),
            ("aligncam_height", "int", 0, _("Align Camera Height")),
            ("aligncam_angle", "0,90,180,270", 0, _("Align Camera Angle")),
            ("webcam", "int", 0, _("Web Camera")),
            ("webcam_width", "int", 0, _("Web Camera Width")),
            ("webcam_height", "int", 0, _("Web Camera Height")),
            ("webcam_angle", "0,90,180,270", 0, _("Web Camera Angle")),
        ]


# =============================================================================
# Web pendant, in [Connection], taken when the pendant starts
# =============================================================================
class PendantConfig(_Base):
    def __init__(self, master):
        _Base.__init__(self, master, "Connection")
        self.variables = [
            ("", "sep", "", _("Restart pendant to apply")),
            ("pendantport", "int", 8080, _("Pendant port")),
            ("pendantremote", "bool", 0, _("Pendant allow remote")),
        ]

    # ----------------------------------------------------------------------
    def update(self):
        self.save()  # into the config now, so a pendant restart takes it
        return False


# =============================================================================
# CNC machine configuration
# =============================================================================
class Config(_Base):
    def __init__(self, master):
        _Base.__init__(self, master)
        self.name = "CNC"
        self.variables = [
            ("units", "bool", 0, _("Units (inches)")),
            ("lasercutter", "bool", 0, _("Laser Cutter")),
            ("laseradaptive", "bool", 0, _("Laser Adaptive Power")),
            ("doublesizeicon", "bool", 0, _("Double Size Icon")),
            ("enable6axisopt", "bool", 0, _("Enable 6 Axis Displays")),
            ("acceleration_x", "mm", 25.0, _("Acceleration x")),
            ("acceleration_y", "mm", 25.0, _("Acceleration y")),
            ("acceleration_z", "mm", 5.0, _("Acceleration z")),
            ("feedmax_x", "mm", 3000.0, _("Feed max x")),
            ("feedmax_y", "mm", 3000.0, _("Feed max y")),
            ("feedmax_z", "mm", 2000.0, _("Feed max z")),
            ("travel_x", "mm", 200, _("Travel x")),
            ("travel_y", "mm", 200, _("Travel y")),
            ("travel_z", "mm", 100, _("Travel z")),
            ("round", "int", 4, _("Decimal digits")),
            ("accuracy", "mm", 0.1, _("Plotting Arc accuracy")),
            ("startup", "str", "G90", _("Start up")),
            ("spindlemin", "int", 0, _("Spindle min (RPM)")),
            ("spindlemax", "int", 12000, _("Spindle max (RPM)")),
            ("drozeropad", "int", 0, _("DRO Zero padding")),
            ("header", "text", "", _("Header gcode")),
            ("footer", "text", "", _("Footer gcode")),
            ("init", "text", "", _("Connection init string")),
        ]

    # ----------------------------------------------------------------------
    # Update variables after edit command
    # ----------------------------------------------------------------------
    def update(self):
        self.master.inches = self["units"]
        self.master.digits = int(self["round"])
        self.master.cnc().decimal = self.master.digits
        self.master.cnc().startup = self["startup"]
        self.master.gcode.header = self["header"]
        self.master.gcode.footer = self["footer"]
        return False


# =============================================================================
# Material database
# =============================================================================
class Material(DataBase):
    def __init__(self, master):
        DataBase.__init__(self, master, "Material")
        self.variables = [
            ("name", "db", "", _("Name")),
            ("comment", "str", "", _("Comment")),
            ("feed", "mm", 10.0, _("Feed")),
            ("feedz", "mm", 1.0, _("Plunge Feed")),
            ("stepz", "mm", 1.0, _("Depth Increment")),
        ]

    # ----------------------------------------------------------------------
    # Update variables after edit command
    # ----------------------------------------------------------------------
    def update(self):
        # update ONLY if stock material is empty:
        stockmat = self.master["stock"]["material"]
        if stockmat == "" or stockmat == self["name"]:
            self.master.cnc()["cutfeed"] = self.fromMm("feed")
            self.master.cnc()["cutfeedz"] = self.fromMm("feedz")
            self.master.cnc()["stepz"] = self.fromMm("stepz")
        return False


# =============================================================================
# EndMill Bit database
# =============================================================================
class EndMill(DataBase):
    def __init__(self, master):
        DataBase.__init__(self, master, "EndMill")
        self.buttons.remove("rename")  # the name row is only a selection
        self.help = _(
            "Every end mill has a unique T number\nfor tool changes "
            "(e.g. T2 M6).\nNew end mills get the lowest free one.\n"
            "Elsewhere it is referred to by its T number."
        ) + "\n\n#endmills"
        self.variables = [
            ("endmill", "db", "", _("End Mill")),
            ("number", "int", 0, _("T number")),
            ("name", "str", "", _("Name")),
            ("", "sep", "", _("Cut Geometry")),
            ("shape", "list", "", _("Shape")),
            ("diameter", "mm", 3.175, _("Diameter")),
            (
                "tip",
                "mm",
                "",
                _("Tip"),
                _("V-cutting: diameter of the flat tip, 0 for a sharp one. "
                  "Offset, Pocket etc. use it instead of the diameter, "
                  "unless it is 0. Radiused: radius of the corners"),
            ),
            ("angle", "float", "", _("Angle")),
            ("length", "mm", 20.0, _("Length")),
            ("stepover", "float", 40.0, _("Stepover %")),
            ("", "sep", "", _("Details")),
            ("comment", "str", "", _("Comment")),
            ("flutes", "int", 2, _("Flutes")),
            ("axis", "mm", 3.175, _("Shank diameter")), #Not used in CAM, just informative!
            ("type", "list", "", _("Type")),
            ("material", "list", "", _("Material")),
            ("coating", "list", "", _("Coating")),
        ]

    # ----------------------------------------------------------------------
    # Update variables after edit command
    # ----------------------------------------------------------------------
    def update(self):
        self.master.cnc()["diameter"] = self.cutDiameter()
        self.master.cnc()["stepover"] = self["stepover"]
        return True  # the label in the selection row may have changed

    # ----------------------------------------------------------------------
    def _size(self, name, i):
        return self.master.fromMm(
            float(self.values.get("%s.%s" % (name, i)) or 0))

    def cutDiameter(self, i=None):
        """Diameter the paths are offset for, a V-bit cuts with its tip"""
        if i is None:
            i = self.current
        vbit = self.values.get("shape.%s" % (i)) == "V-cutting"
        return vbit and self._size("tip", i) or self._size("diameter", i)

    # ----------------------------------------------------------------------
    # Every end mill has a unique positive T number, its key
    # ----------------------------------------------------------------------
    def _num(self, i):
        return self.values.get("number.%d" % (i))

    # ----------------------------------------------------------------------
    def _renumber(self, *todo):
        """Give the end mills todo the lowest numbers no other one uses"""
        used = {self._num(i) for i in range(self.n) if i not in todo}
        free = (t for t in itertools.count(1) if t not in used)
        for i in todo:
            self.values["number.%d" % (i)] = next(free)

    # ----------------------------------------------------------------------
    def _index(self, key):
        """End mill with T number key"""
        for i in range(self.n):
            if str(self._num(i)) == str(key):
                return i
        return None

    # ----------------------------------------------------------------------
    def _label(self, i):
        sizes = ["%g%s" % (round(size, self.master.digits),
                           "in" if self.master.inches else "mm")
                 for size in (self._size("diameter", i), self.cutDiameter(i))]
        if sizes[0] == sizes[1]:
            del sizes[1]
        return "[T%02d] %s (%s)" % (
            self._num(i), self.values.get("name.%d" % (i), ""),
            ", tip ".join(sizes))

    # ----------------------------------------------------------------------
    def items(self):
        return [(str(self._num(i)), self._label(i))
                for i in sorted(range(self.n), key=self._num)]

    def label(self, key=None):
        i = self.current if key is None else self._index(key)
        return "" if i is None else self._label(i)

    def toolChange(self, key):
        """Tool change to the end mill with T number key, commented out: it
        only tells which one to use"""
        label = self.label(key).partition(" ")[2]
        return f";T{key} M6 ({label.replace('(', '').replace(')', '')})"

    def get(self, key, field):
        """Field of the end mill with T number key"""
        i = self._index(key)
        return "" if i is None else self.values.get("%s.%d" % (field, i), "")

    # ----------------------------------------------------------------------
    def makeCurrent(self, key):
        i = self._index(key)
        if i is None:
            return False
        self.current = i
        self.update()
        return True

    # ----------------------------------------------------------------------
    def __setitem__(self, name, value):
        if name == "number" and self.current is not None:
            if not isinstance(value, int) or value < 1:
                messagebox.showerror(
                    _("Tool number"),
                    _("The tool number must be a positive integer."))
                return
            for i in range(self.n):
                if i != self.current and self._num(i) == value:
                    if not messagebox.askyesno(
                            _("Tool number"),
                            _("T{0} is already used by '{1}'.\n"
                              "Swap the numbers, so it becomes T{2}?")
                            .format(value, self._label(i), self["number"])):
                        return
                    self.values["number.%d" % (i)] = self["number"]
        _Base.__setitem__(self, name, value)

    # ----------------------------------------------------------------------
    def load(self):
        DataBase.load(self)
        # renumber end mills with a missing or duplicate number
        seen, todo = set(), []
        for i in range(self.n):
            if self._num(i) < 1 or self._num(i) in seen:
                todo.append(i)
            seen.add(self._num(i))
        self._renumber(*todo)

    # ----------------------------------------------------------------------
    def add(self, rename=True):
        self._renumber(self.n)  # the slot the new end mill goes to
        DataBase.add(self, rename=False)
        if rename:  # start editing the name
            self._sendReturn([v[0] for v in self.variables].index("name"))

    # ----------------------------------------------------------------------
    def clone(self):
        DataBase.clone(self)
        if self.n:
            self._renumber(self.current)
            self.populate()


# =============================================================================
# Stock material on worksurface
# =============================================================================
class Stock(DataBase):
    def __init__(self, master):
        DataBase.__init__(self, master, "Stock")
        self.variables = [
            ("name", "db", "", _("Name")),
            ("comment", "str", "", _("Comment")),
            ("material", "db", "", _("Material")),
            ("safe", "mm", 3.0, _("Safe Z")),
            ("surface", "mm", 0.0, _("Surface Z")),
            ("thickness", "mm", 5.0, _("Thickness")),
        ]

    # ----------------------------------------------------------------------
    # Update variables after edit command
    # ----------------------------------------------------------------------
    def update(self):
        self.master.cnc()["safe"] = self.fromMm("safe")
        self.master.cnc()["surface"] = self.fromMm("surface")
        self.master.cnc()["thickness"] = self.fromMm("thickness")
        if self["material"]:
            self.master["material"].makeCurrent(self["material"])
        return False


# =============================================================================
# Controller setup
# =============================================================================
class Controller(_Base):
    def __init__(self, master):
        _Base.__init__(self, master)
        self.name = "Controller"
        self.variables = [
            ("grbl_0", "float", 10, _("$0 Step pulse time [us]")),
            ("grbl_1", "int", 25, _("$1 Step idle delay [ms]")),
            ("grbl_2", "int", 0, _("$2 Step port invert [mask]")),
            ("grbl_3", "int", 0, _("$3 Direction port invert [mask]")),
            ("grbl_4", "bool", 0, _("$4 Step enable invert")),
            ("grbl_5", "bool", 0, _("$5 Limit pins invert")),
            ("grbl_6", "bool", 0, _("$6 Probe pin invert")),
            ("grbl_10", "int", 1, _("$10 Status report [mask]")),
            ("grbl_11", "float", 0.010, _("$11 Junction deviation [mm]")),
            ("grbl_12", "float", 0.002, _("$12 Arc tolerance [mm]")),
            ("grbl_13", "bool", 0, _("$13 Report inches")),
            ("grbl_20", "bool", 0, _("$20 Soft limits")),
            ("grbl_21", "bool", 0, _("$21 Hard limits")),
            ("grbl_22", "bool", 0, _("$22 Homing cycle")),
            ("grbl_23", "int", 0, _("$23 Homing direction invert [mask]")),
            ("grbl_24", "float", 25.0, _("$24 Homing feed [mm/min]")),
            ("grbl_25", "float", 500.0, _("$25 Homing seek [mm/min]")),
            ("grbl_26", "int", 250, _("$26 Homing debounce [ms]")),
            ("grbl_27", "float", 1.0, _("$27 Homing pull-off [mm]")),
            ("grbl_30", "float", 1000.0, _("$30 Max spindle speed [RPM]")),
            ("grbl_31", "float", 0.0, _("$31 Min spindle speed [RPM]")),
            ("grbl_32", "bool", 0, _("$32 Laser mode enable")),
            ("grbl_100", "float", 250.0, _("$100 X steps/mm")),
            ("grbl_101", "float", 250.0, _("$101 Y steps/mm")),
            ("grbl_102", "float", 250.0, _("$102 Z steps/mm")),
            ("grbl_110", "float", 500.0, _("$110 X max rate [mm/min]")),
            ("grbl_111", "float", 500.0, _("$111 Y max rate [mm/min]")),
            ("grbl_112", "float", 500.0, _("$112 Z max rate [mm/min]")),
            ("grbl_120", "float", 10.0, _("$120 X acceleration [mm/sec^2]")),
            ("grbl_121", "float", 10.0, _("$121 Y acceleration [mm/sec^2]")),
            ("grbl_122", "float", 10.0, _("$122 Z acceleration [mm/sec^2]")),
            ("grbl_130", "float", 200.0, _("$130 X max travel [mm]")),
            ("grbl_131", "float", 200.0, _("$131 Y max travel [mm]")),
            ("grbl_132", "float", 200.0, _("$132 Z max travel [mm]")),
            ("grbl_140", "float", 200.0, _("$140 X homing pull-off [mm]")),
            ("grbl_141", "float", 200.0, _("$141 Y homing pull-off [mm]")),
            ("grbl_142", "float", 200.0, _("$142 Z homing pull-off [mm]")),
        ]
        self.buttons.append("exe")

    # ----------------------------------------------------------------------
    @staticmethod
    def _grblValue(t, value):
        """Convert a $$ setting value to the tool's type. Some firmwares
        report integer settings with decimals, e.g. $26=250.000"""
        value = float(value)
        return value if t == "float" else int(value)

    # ----------------------------------------------------------------------
    def execute(self, app):
        lines = []
        for n, t, d, _c in self.variables:
            v = self[n]
            try:
                if v == self._grblValue(t, CNC.vars[n]):
                    continue
            except (KeyError, ValueError):
                continue
            lines.append(f"${n[5:]}={str(v)}")
            lines.append("%wait")
        lines.append("$$")
        app.submit(lines)

    # ----------------------------------------------------------------------
    def beforeChange(self, app):
        app.sendGCode("$$")
        time.sleep(1)

    # ----------------------------------------------------------------------
    def populate(self):
        for var in self.variables:
            n, t, d, lp = var[:4]
            try:
                self.values[n] = self._grblValue(t, CNC.vars[n])
            except (KeyError, ValueError):
                pass
        _Base.populate(self)


# =============================================================================
# Tools container class
# =============================================================================
class Tools:
    def __init__(self, gcode):
        self.gcode = gcode
        self.inches = False
        self.digits = 4
        self.active = StringVar()

        self.tools = {}
        self.buttons = {}
        self.widget = {}
        self.listbox = None

        # CNC should be first to load the inches
        for cls in [
            Camera,
            Config,
            PendantConfig,
            Font,
            Color,
            Controller,
            EndMill,
            Events,
            Material,
            Shortcut,
            Stock,
        ]:
            tool = cls(self)
            self.addTool(tool)

        # Every module of the plugins package is a tool
        for name, module in submodules(plugins, Utils.addException):
            try:
                self.addTool(module.Tool(self))
            except Exception:  # no Tool, or a bug in it: report, run without
                Utils.addException()

    # ----------------------------------------------------------------------
    def addTool(self, tool):
        self.tools[tool.name.upper()] = tool

    # ----------------------------------------------------------------------
    # Return a list of plugins (sorted by ribbon order, then name)
    # ----------------------------------------------------------------------
    def pluginList(self):
        plugins = [x for x in self.tools.values() if x.plugin]
        return sorted(plugins, key=lambda t: (t.order, t.name))

    # ----------------------------------------------------------------------
    def setListbox(self, listbox):
        self.listbox = listbox

    # ----------------------------------------------------------------------
    def setWidget(self, name, widget):
        self.widget[name] = widget

    # ----------------------------------------------------------------------
    def __getitem__(self, name):
        return self.tools[name.upper()]

    # ----------------------------------------------------------------------
    def getActive(self):
        try:
            return self.tools[self.active.get().upper()]
        except Exception:
            self.active.set("CNC")
            return self.tools["CNC"]

    # ----------------------------------------------------------------------
    def setActive(self, value):
        self.active.set(value)

    # ----------------------------------------------------------------------
    def toMm(self, value):
        if self.inches:
            return value * 25.4
        else:
            return value

    # ----------------------------------------------------------------------
    def fromMm(self, value):
        if self.inches:
            return value / 25.4
        else:
            return value

    # ----------------------------------------------------------------------
    def names(self):
        lst = [x.name for x in self.tools.values()]
        lst.sort()
        return lst

    # ----------------------------------------------------------------------
    # Load from config file
    # ----------------------------------------------------------------------
    def loadConfig(self):
        self.active.set(Utils.getStr(Utils.__prg__, "tool", "CNC"))
        for tool in self.tools.values():
            tool.load()

    # ----------------------------------------------------------------------
    # Save to config file
    # ----------------------------------------------------------------------
    def saveConfig(self):
        Utils.setStr(Utils.__prg__, "tool", self.active.get())
        for tool in self.tools.values():
            tool.save()

    # ----------------------------------------------------------------------
    def cnc(self):
        return self.gcode.cnc

    # ----------------------------------------------------------------------
    def addButton(self, name, button):
        self.buttons[name] = button

    # ----------------------------------------------------------------------
    def activateButtons(self, tool):
        for btn in self.buttons.values():
            btn.config(state=DISABLED)
        for name in tool.buttons:
            self.buttons[name].config(state=NORMAL)
        # Execute button shows the (translated) name and icon of the tool
        self.buttons["exe"].config(text=_(tool.name),
                                   image=Utils.icons[tool.icon or "gear"])


# =============================================================================
# DataBase Group
# =============================================================================
class DataBaseGroup(CNCRibbon.ButtonGroup):
    def __init__(self, master, app):
        CNCRibbon.ButtonGroup.__init__(self, master, N_("Database"), app)
        self.grid3rows()

        # ---
        col, row = 0, 0
        b = Ribbon.LabelRadiobutton(
            self.frame,
            image=Utils.icons["stock32"],
            text=_("Stock"),
            compound=TOP,
            anchor=W,
            variable=app.tools.active,
            value="Stock",
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, rowspan=3, padx=2, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Stock material currently on machine"))
        self.addWidget(b)

        # ===
        col, row = 1, 0
        b = Ribbon.LabelRadiobutton(
            self.frame,
            image=Utils.icons["material"],
            text=_("Material"),
            compound=LEFT,
            anchor=W,
            variable=app.tools.active,
            value="Material",
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=0, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Editable database of material properties"))
        self.addWidget(b)

        # ---
        row += 1
        b = Ribbon.LabelRadiobutton(
            self.frame,
            image=Utils.icons["endmill"],
            text=_("End Mill"),
            compound=LEFT,
            anchor=W,
            variable=app.tools.active,
            value="EndMill",
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=0, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Editable database of EndMills properties"))
        self.addWidget(b)

        # ---
        row += 1
        b = Ribbon.LabelButton(
            self.frame,
            app,
            "<<ToolRename>>",
            image=Utils.icons["rename"],
            text=_("Rename"),
            compound=LEFT,
            anchor=W,
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=0, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Edit name of current operation/object"))
        self.addWidget(b)
        app.tools.addButton("rename", b)

        # ===
        col, row = 2, 0
        b = Ribbon.LabelButton(
            self.frame,
            app,
            "<<ToolAdd>>",
            image=Utils.icons["add"],
            text=_("Add"),
            compound=LEFT,
            anchor=W,
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=0, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Add a new operation/object"))
        self.addWidget(b)
        app.tools.addButton("add", b)

        # ---
        row += 1
        b = Ribbon.LabelButton(
            self.frame,
            app,
            "<<ToolClone>>",
            image=Utils.icons["clone"],
            text=_("Clone"),
            compound=LEFT,
            anchor=W,
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=0, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Clone selected operation/object"))
        self.addWidget(b)
        app.tools.addButton("clone", b)

        # ---
        row += 1
        b = Ribbon.LabelButton(
            self.frame,
            app,
            "<<ToolDelete>>",
            image=Utils.icons["x"],
            text=_("Delete"),
            compound=LEFT,
            anchor=W,
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=0, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Delete selected operation/object"))
        self.addWidget(b)
        app.tools.addButton("delete", b)


# =============================================================================
# CAM Group
# Ribbon layout (preserved via plugin group + order):
#   CAM-core-big  → large buttons  (Cut, Offset, Drill, ...)
#   CAM-core      → compact buttons (Tabs, DragKnife, Island, ...)
#   CAM           → more compact buttons
# =============================================================================
class CAMGroup(CNCRibbon.ButtonMenuGroup):
    def __init__(self, master, app):
        CNCRibbon.ButtonMenuGroup.__init__(self, master, N_("CAM"), app)
        self.grid3rows()

        col = 0
        for tool in self._pluginsIn("CAM-core-big"):
            b = self._pluginButton(tool, large=True)
            b.grid(row=0, column=col, rowspan=3, padx=1, pady=0, sticky=NSEW)
            col += 1

        row = 0
        for tool in self._pluginsIn("CAM-core", "CAM"):
            b = self._pluginButton(tool, large=False)
            b.grid(row=row, column=col, padx=2, pady=0, sticky=NSEW)
            row += 1
            if row == 3:
                col += 1
                row = 0

        # What happens to the source blocks of the CAM operations
        if row:
            col += 1
        self.replaceOriginal = BooleanVar(
            value=Utils.getBool(Utils.__prg__, "replaceoriginal", False))
        b = Ribbon.LabelCheckbutton(
            self.frame,
            image=Utils.icons["replacement"],
            text=_("REPLACE"),
            compound=LEFT,
            anchor=W,
            variable=self.replaceOriginal,
            command=self._replaceOriginal,
            background=Ribbon._BACKGROUND,
        )
        b.config(selectcolor="#FF6060")  # red while originals get deleted
        b.grid(row=0, column=col, padx=2, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(
            b,
            _("Delete the original blocks after a CAM operation instead of "
              "disabling them. Islands and tabs are always kept."),
        )
        self.addWidget(b)
        app.gcode.replaceOriginal = self.replaceOriginal.get()

        # Same as in the Editor, e.g. for the holes of an imported DXF
        for row, (event, icon, text, tip) in enumerate((
            ("<<Join>>", "union", _("Join"), _("Join selected blocks")),
            ("<<Split>>", "cut", _("Split"), _("Split selected blocks")),
        ), 1):
            b = Ribbon.LabelButton(
                self.frame,
                app,
                event,
                image=Utils.icons[icon],
                text=text,
                compound=LEFT,
                anchor=W,
                background=Ribbon._BACKGROUND,
            )
            b.config(borderwidth=0, padx=1)  # icon aligned as REPLACE
            b.grid(row=row, column=col, padx=2, pady=0, sticky=NSEW)
            tkExtra.Balloon.set(b, tip)
            self.addWidget(b)

    # ----------------------------------------------------------------------
    def _replaceOriginal(self):
        value = self.replaceOriginal.get()
        self.app.gcode.replaceOriginal = value
        Utils.setBool(Utils.__prg__, "replaceoriginal", value)

    # ----------------------------------------------------------------------
    def _pluginsIn(self, *groups):
        return [t for t in self.app.tools.pluginList() if t.group in groups]

    # ----------------------------------------------------------------------
    def _pluginButton(self, tool, large=False):
        app = self.app
        icon = tool.icon + "32" if large else tool.icon
        compound = TOP if large else LEFT
        if tool.oneshot:
            b = Ribbon.LabelButton(
                self.frame,
                image=Utils.icons[icon],
                text=_(tool.name),
                compound=compound,
                anchor=W,
                command=lambda a=app, t=tool: a.tools[t.name.upper()].execute(a),
                background=Ribbon._BACKGROUND,
            )
            b.config(borderwidth=0, padx=1)  # icon aligned as the radiobuttons
        else:
            b = Ribbon.LabelRadiobutton(
                self.frame,
                image=Utils.icons[icon],
                text=_(tool.name),
                compound=compound,
                anchor=W,
                variable=app.tools.active,
                value=tool.name,
                background=Ribbon._BACKGROUND,
            )
        tkExtra.Balloon.set(b, tool.__doc__)
        self.addWidget(b)
        return b

    # ----------------------------------------------------------------------
    def createMenu(self):
        menu = Menu(self, tearoff=0)
        self._oneshotVar = BooleanVar(value=False)
        for group in ("Artistic", "Generator", "Development", "Deprecated"):
            submenu = Menu(menu, tearoff=0)
            menu.add_cascade(label=group, menu=submenu)
            for tool in self.app.tools.pluginList():
                if tool.group != group:
                    continue
                if tool.oneshot:
                    # Checkbutton without indicator: reserves the same
                    # indicator column as the radiobuttons, so labels align
                    submenu.add_checkbutton(
                        label=_(tool.name),
                        image=Utils.icons[tool.icon],
                        compound=LEFT,
                        indicatoron=False,
                        variable=self._oneshotVar,
                        onvalue=False,
                        offvalue=False,
                        command=lambda a=self.app, t=tool: a.tools[
                            t.name.upper()
                        ].execute(a),
                    )
                else:
                    submenu.add_radiobutton(
                        label=_(tool.name),
                        image=Utils.icons[tool.icon],
                        compound=LEFT,
                        variable=self.app.tools.active,
                        value=tool.name,
                    )
        return menu


# =============================================================================
# Config
# =============================================================================
class ConfigGroup(CNCRibbon.ButtonMenuGroup):
    def __init__(self, master, app):
        CNCRibbon.ButtonMenuGroup.__init__(self, master, N_("Config"), app)
        self.grid3rows()

        # ===
        col, row = 0, 0
        f = Frame(self.frame)
        f.grid(row=row, column=col, columnspan=2, padx=0, pady=0, sticky=NSEW)

        b = Label(f, image=Utils.icons["globe"], background=Ribbon._BACKGROUND)
        b.pack(side=LEFT)

        self.language = Ribbon.LabelCombobox(
            f, command=self.languageChange, width=16)
        self.language.pack(side=RIGHT, fill=X, expand=YES)
        tkExtra.Balloon.set(
            self.language, _("Change program language restart is required")
        )
        self.addWidget(self.language)

        self.fillLanguage()

        # ===
        row += 1
        b = Ribbon.LabelRadiobutton(
            self.frame,
            image=Utils.icons["config"],
            text=_("Config"),
            compound=LEFT,
            anchor=W,
            variable=app.tools.active,
            value="CNC",
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=1, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Machine configuration for bCNC"))
        self.addWidget(b)

        # ---
        col += 1
        b = Ribbon.LabelRadiobutton(
            self.frame,
            image=Utils.icons["shortcut"],
            text=_("Shortcuts"),
            compound=LEFT,
            anchor=W,
            variable=app.tools.active,
            value="Shortcut",
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=1, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Shortcuts configuration"))
        self.addWidget(b)

        # ---
        row += 1
        col = 0
        b = Ribbon.LabelRadiobutton(
            self.frame,
            image=Utils.icons["mcu"],
            text=_("Controller"),
            compound=LEFT,
            anchor=W,
            variable=app.tools.active,
            value="Controller",
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=1, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Controller (GRBL) configuration"))
        self.addWidget(b)

        # ---
        col += 1
        b = Ribbon.LabelRadiobutton(
            self.frame,
            image=Utils.icons["camera"],
            text=_("Camera"),
            compound=LEFT,
            anchor=W,
            variable=app.tools.active,
            value="Camera",
            background=Ribbon._BACKGROUND,
        )
        b.grid(row=row, column=col, padx=1, pady=0, sticky=NSEW)
        tkExtra.Balloon.set(b, _("Camera Configuration"))
        self.addWidget(b)

    # ----------------------------------------------------------------------
    def fillLanguage(self):
        self.language.set(Utils.LANGUAGES.get(Utils.language, ""))
        self.language.fill(list(sorted(Utils.LANGUAGES.values())))

    # ----------------------------------------------------------------------
    def languageChange(self):
        lang = self.language.get()
        # find translation
        for a, b in Utils.LANGUAGES.items():
            if b == lang:
                if Utils.language == a:
                    return
                Utils.language = a
                Utils.setStr(Utils.__prg__, "language", Utils.language)
                messagebox.showinfo(
                    _("Language change"),
                    _("Please restart the program."),
                    parent=self.winfo_toplevel(),
                )
                return

    # ----------------------------------------------------------------------
    def createMenu(self):
        menu = Menu(self, tearoff=0)
        menu.add_command(
            label=_("User File"),
            image=Utils.icons["about"],
            compound=LEFT,
            command=self.app.showUserFile,
        )
        menu.add_radiobutton(
            label=_("Events"),
            image=Utils.icons["event"],
            compound=LEFT,
            variable=self.app.tools.active,
            value="Events",
        )
        menu.add_radiobutton(
            label=_("Pendant"),
            image=Utils.icons["start_pendant"],
            compound=LEFT,
            variable=self.app.tools.active,
            value="Connection",
        )
        menu.add_radiobutton(
            label=_("Canvas colors"),
            image=Utils.icons["color"],
            compound=LEFT,
            variable=self.app.tools.active,
            value="Color",
        )
        menu.add_radiobutton(
            label=_("Fonts"),
            image=Utils.icons["font"],
            compound=LEFT,
            variable=self.app.tools.active,
            value="Font",
        )

        return menu


# =============================================================================
# Tools Frame
# =============================================================================
class ToolsFrame(CNCRibbon.PageFrame):
    def __init__(self, master, app):
        CNCRibbon.PageFrame.__init__(self, master, "CAM", app)
        self.tools = app.tools

        paned = PanedWindow(self, orient=VERTICAL)
        paned.pack(expand=YES, fill=BOTH)

        frame = Frame(paned)
        paned.add(frame)

        b = Button(
            frame,
            text=_("Execute"),
            image=Utils.icons["gear"],
            compound=LEFT,
            foreground="DarkRed",
            activeforeground="DarkRed",
            activebackground="LightYellow",
            font=_EXE_FONT,
            command=self.execute,
        )
        b.pack(side=TOP, fill=X)
        self.tools.addButton("exe", b)

        self.toolList = tkExtra.MultiListbox(
            frame,
            ((_("Name"), 24, None), (_("Value"), 12, None)),
            height=20,
            header=False,
            stretch="last",
            background=tkExtra.GLOBAL_CONTROL_BACKGROUND,
        )
        self.toolList.sortAssist = None
        lb = self.toolList.listbox(0)  # keep long names pinned to the left
        lb.config(xscrollcommand=lambda *a: lb.xview_moveto(0))
        self.toolList.pack(fill=BOTH, expand=YES)
        self.toolList.bindList("<Double-1>", self.help)
        self.toolList.bindList("<Return>", self.edit)
        self.toolList.bindList("<Key-space>", self.edit)
        self.toolList.listbox(1).bind("<ButtonRelease-1>", self.edit)
        # Replace listbox popup on value column: clear blankable colors, else menu
        self.toolList.listbox(1).bind("<Button-3>", self.colorClearOrMenu)
        self.tools.setListbox(self.toolList)
        self.addWidget(self.toolList)

        frame = Frame(paned)
        paned.add(frame)

        toolHelp = Text(frame, width=20, height=5, wrap=WORD, padx=4)
        toolHelp.pack(side=LEFT, expand=YES, fill=BOTH)
        scroll = Scrollbar(frame, command=toolHelp.yview)
        scroll.pack(side=RIGHT, fill=Y)
        toolHelp.configure(yscrollcommand=scroll.set)
        self.addWidget(toolHelp)
        toolHelp.config(state=DISABLED)

        self.tools.setWidget("paned", paned)
        self.tools.setWidget("toolHelpFrame", frame)
        self.tools.setWidget("toolHelp", toolHelp)

        app.tools.active.trace_add('write', self.change)
        self.change()

    # ----------------------------------------------------------------------
    # Populate listbox with new values
    # ----------------------------------------------------------------------
    def change(self, a=None, b=None, c=None):
        tool = self.tools.getActive()
        tool.beforeChange(self.app)
        tool.populate()
        tool.update()
        self.tools.activateButtons(tool)

    populate = change

    # ----------------------------------------------------------------------
    # Edit tool listbox
    # ----------------------------------------------------------------------
    def help(self, event=None, rename=False):
        item = self.toolList.get(self.toolList.curselection())[0]
        for var in self.tools.getActive().variables:
            if var[3] == item or _(var[3]) == item:
                varname = var[0]
                helpname = f"Help for ({varname}) {item}"
                if len(var) > 4 and var[4] is not None:
                    helptext = var[4]
                else:
                    helptext = f"{helpname}:\nnot available yet!"
                messagebox.showinfo(helpname, helptext)

    # ----------------------------------------------------------------------
    # Right-click value column: clear blankable color, else listbox menu
    # ----------------------------------------------------------------------
    def colorClearOrMenu(self, event):
        tool = self.tools.getActive()
        lb = self.toolList.listbox(1)
        active = lb.nearest(event.y)
        self.toolList.activate(active)
        try:
            n, t = tool.variables[active][:2]
        except (IndexError, TypeError, AttributeError):
            return lb.popupMenu(event)
        if t == "color" and tool.colorAllowClear(n):
            tool[n] = ""
            tool.update()
            tool.populate()
            return "break"
        return lb.popupMenu(event)

    # ----------------------------------------------------------------------
    # Edit tool listbox
    # ----------------------------------------------------------------------
    def edit(self, event=None):
        sel = self.toolList.curselection()
        if not sel:
            return
        if sel[0] == 0 and (event is None or event.keysym == 0):
            self.tools.getActive().rename()
        else:
            self.tools.getActive().edit(event)

    # ----------------------------------------------------------------------
    def execute(self, event=None):
        self.tools.getActive().execute(self.app)

    # ----------------------------------------------------------------------
    def add(self, event=None):
        self.tools.getActive().add()

    # ----------------------------------------------------------------------
    def delete(self, event=None):
        self.tools.getActive().delete()

    # ----------------------------------------------------------------------
    def clone(self, event=None):
        self.tools.getActive().clone()

    # ----------------------------------------------------------------------
    def rename(self, event=None):
        self.tools.getActive().rename()

    # ----------------------------------------------------------------------


# =============================================================================
# Tools Page
# =============================================================================
class ToolsPage(CNCRibbon.Page):
    __doc__ = _("GCode manipulation tools and user plugins")
    _name_ = N_("CAM")
    _icon_ = "tools"

    # ----------------------------------------------------------------------
    # Add a widget in the widgets list to enable disable during the run
    # ----------------------------------------------------------------------
    def register(self):
        self._register(
            (
                ConfigGroup,
                DataBaseGroup,
                CAMGroup,
                # GeneratorGroup,
                # ArtisticGroup,
                # MacrosGroup,
            ),
            (ToolsFrame,),
        )

    # ----------------------------------------------------------------------
    def edit(self, event=None):
        CNCRibbon.Page.frames["CAM"].edit()

    # ----------------------------------------------------------------------
    def add(self, event=None):
        CNCRibbon.Page.frames["CAM"].add()

    # ----------------------------------------------------------------------
    def clone(self, event=None):
        CNCRibbon.Page.frames["CAM"].clone()

    # ----------------------------------------------------------------------
    def delete(self, event=None):
        CNCRibbon.Page.frames["CAM"].delete()

    # ----------------------------------------------------------------------
    def rename(self, event=None):
        CNCRibbon.Page.frames["CAM"].rename()
