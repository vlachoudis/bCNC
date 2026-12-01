"""bCNC program metadata.

Kept free of imports so setup.py can read it without bCNC's runtime dependencies.
"""

# Needed so "from _version import *" exports these dunder names
__all__ = [
    "__author__",
    "__contribute__",
    "__credits__",
    "__date__",
    "__email__",
    "__prg__",
    "__translations__",
    "__version__",
    "__www__",
]

__author__ = "Vasilis Vlachoudis"
__email__ = "vvlachoudis@gmail.com"
__version__ = "1.0.1"
__date__ = "1 December 2026"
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
    "Dutch - @hypothermic\n"
    "French - @ThierryM\n"
    "German - @feistus, @SteveMoto\n"
    "Italian - @onekk\n"
    "Japanese - @stm32f1\n"
    "Korean - @jjayd\n"
    "Portuguese - @moacirbmn \n"
    "Russian - @minithc\n"
    "Simplified Chinese - @Bluermen\n"
    "Spanish - @carlosgs\n"
    "Traditional Chinese - @Engineer2Designer"
)
