# Test tools

Machines for bCNC to talk to, from the lightest to real hardware. The unit
and integration tests themselves are in `unittests/`. Run them in parallel
(pytest-xdist, the integration tests mostly wait) as the CI does, the shaders
of `unittests/opengl` have their own jobs:

    python -m pytest -n 10 --timeout=120 unittests --ignore=unittests/opengl

| Directory | What | Needs |
|---|---|---|
| `fake/` | Fake controllers in Python (`fake-grbl.py`, `fake-marlin.py`): the default machines of `unittests/integration`, run in CI | Python |
| `host/` | Real firmware built to run on the PC: Marlin (`build-marlin-sim.sh`) | PlatformIO, a C++ compiler |
| `emulator/` | Real firmware in an emulator: Prusa MK4 (Buddy) in Mini404 (`qemu-buddy/`) | ~1.5 GB of downloads, see its `build.sh` |
| `firmware/` | For real boards: Marlin for an Arduino Mega (`build-marlin-mega.sh`), Arduino sketches (`arduino/`), the settings of the boards of `hardware/` | The board, PlatformIO or the Arduino IDE |
| `hardware/` | Test harness against real boards, see its `README.md` | A board on a serial port |

How to run each one is in the comment at the top of its script.
