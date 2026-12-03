"""File formats: every FileFormat subclass in the modules of this package
is registered on first use, a new format is one more module here."""

import contextlib
import importlib
import os
import pkgutil
import traceback


class FormatError(Exception):
    """The file could not be loaded or saved, the message is for the user."""


class FileFormat:
    name = ""  # label in the file dialogs
    extensions = ()  # lowercase with the dot
    saveExtensions = None  # when save takes other extensions than load
    target = "gcode"  # what is loaded and saved: "gcode", "probe", "orient"
    native = False  # bCNC G-code, nothing lost by saving
    priority = 50  # order in the file dialogs
    load = None  # load(self, gcode, filename), into gcode or its target
    save = None  # save(self, gcode, filename) -> bool

    def exts(self, mode):
        if mode == "save":
            if self.save is None:
                return ()
            return self.saveExtensions or self.extensions
        if self.load is None or (mode == "import" and self.target != "gcode"):
            return ()
        return self.extensions


_formats = []


def formats():
    if not _formats:
        import Utils  # noqa: F401 installs _() the format modules use
        for info in pkgutil.iter_modules(__path__):
            if info.name.startswith("_"):
                continue
            try:
                module = importlib.import_module(f"{__name__}.{info.name}")
            except Exception:
                traceback.print_exc()
                continue
            _formats.extend(
                cls() for cls in vars(module).values()
                if isinstance(cls, type) and issubclass(cls, FileFormat)
                and cls.__module__ == module.__name__)
        _formats.sort(key=lambda f: f.priority)
    return _formats


def find(filename, mode="load"):
    """The format for filename, bCNC G-code for an unknown extension."""
    ext = os.path.splitext(filename)[1].lower()
    for fmt in formats():
        if ext in fmt.exts(mode):
            return fmt
    return next(f for f in formats() if f.native)


def filetypes(mode="load"):
    """File dialog filters for mode "load", "save" or "import"."""
    rows = [(f.name, tuple("*" + e for e in f.exts(mode)))
            for f in formats() if f.exts(mode)]
    accepted = sum((patterns for _name, patterns in rows), ())
    return [(_("All accepted"), accepted)] + rows + [(_("All"), "*")]


@contextlib.contextmanager
def framed(gcode):
    """Add a Header and a Footer around the blocks added in an empty gcode."""
    empty = not gcode.blocks
    if empty:
        gcode.addBlockFromString("Header", gcode.header)
    yield
    if empty:
        gcode.addBlockFromString("Footer", gcode.footer)
