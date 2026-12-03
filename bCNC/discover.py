"""Find the modules of a package: plugins, controllers, fileformats.

A module is added by dropping its file in the package directory. Modules
starting with "_" are helpers, not listed. The package is imported as
package.module, so no module name can clash with an installed one, and
a frozen (PyInstaller) build lists them as well.
"""

import importlib
import pkgutil
import traceback


def submodules(package):
    """Yield (name, module) of the modules of package, by name; a module
    that fails to import is reported and skipped."""
    for info in pkgutil.iter_modules(package.__path__):
        if info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{package.__name__}.{info.name}")
        except Exception:
            traceback.print_exc()
            continue
        yield info.name, module
