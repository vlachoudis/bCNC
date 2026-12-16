"""bCNC program metadata.

Kept free of non-stdlib imports so setup.py can read it without bCNC's
runtime dependencies.
"""

import os
import subprocess

# Needed so "from _version import *" exports these dunder names
__all__ = [
    "__author__",
    "__contribute__",
    "__credits__",
    "__date__",
    "__email__",
    "__full_version__",
    "__git__",
    "__prg__",
    "__translations__",
    "__version__",
    "__www__",
]

__author__ = "Vasilis Vlachoudis"
__email__ = "vvlachoudis@gmail.com"
__version__ = "1.0.4"
__date__ = "16 December 2026"


def _git_describe():
    """Return `git describe` of the source checkout, or None when not in git.

    Used for display only, so development builds can be told apart from
    releases (e.g. "1.0.0-19-ga66280e-dirty"). Never folded into __version__,
    which must stay a clean PEP 440 string for packaging.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    if not os.path.exists(os.path.join(here, os.pardir, ".git")):
        return None
    try:
        return subprocess.check_output(
            [
                "git", "describe", "--tags", "--dirty", "--always",
                "--match", "[0-9]*.[0-9]*.[0-9]*",
            ],
            cwd=here,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip() or None
    except Exception:
        return None


__git__ = _git_describe()
__full_version__ = f"{__version__} ({__git__})" if __git__ else __version__
__prg__ = "bCNC"
__www__ = "https://github.com/vlachoudis/bCNC"
__contribute__ = (
    "@koneklaudio Alain Lata\n"
    "@effer Filippo Rivato\n"
    "@carlosgs Carlos Garcia Saura\n"
    "@dguerizec\n"
    "@buschhardt\n"
    "@MARIOBASZ\n"
    "@harvie Tomas Mudrunka"
)
__credits__ = (
    "@1bigpig\n"
    "@chamnit Sonny Jeon\n"
    "@harvie Tomas Mudrunka\n"
    "@onekk Carlo\n"
    "@SteveMoto\n"
    "@willadams William Adams"
)
__translations__ = (
    "Czech - @harvie\n"
    "Dutch - @hypothermic\n"
    "French - @ThierryM\n"
    "German - @feistus, @SteveMoto\n"
    "Italian - @onekk\n"
    "Japanese - @stm32f1\n"
    "Korean - @jjayd\n"
    "Polish - @harvie\n"
    "Portuguese - @moacirbmn \n"
    "Russian - @minithc\n"
    "Simplified Chinese - @Bluermen\n"
    "Spanish - @carlosgs\n"
    "Traditional Chinese - @Engineer2Designer\n"
    "Ukrainian - @harvie"
)
