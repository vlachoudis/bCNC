# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka

"""Find the modules of a package: plugins, controllers, fileformats.

A module is added by dropping its file in the package directory. Modules
starting with "_" are helpers, not listed. The package is imported as
package.module, so no module name can clash with an installed one, and
a frozen (PyInstaller) build lists them as well.
"""

import importlib
import pkgutil
import traceback


def submodules(package, onerror=None):
    """Yield (name, module) of the modules of package, by name.

    A module that fails to import is skipped. An ImportError, mostly an
    optional dependency not installed, is only printed; any other error is
    a bug, passed to onerror() called in the except clause (bCNC gives
    Utils.addException, which offers to report it), else printed."""
    for info in pkgutil.iter_modules(package.__path__):
        if info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{package.__name__}.{info.name}")
        except ImportError:
            traceback.print_exc()
            continue
        except Exception:
            (onerror or traceback.print_exc)()
            continue
        yield info.name, module
