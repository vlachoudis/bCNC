# Notes for AI agents

- Always set `BCNC_UNATTENDED=1` when you start bCNC. Otherwise it waits for
  the user to close its dialogs (e.g. the update check of a clean config).
  With it the messages are printed to stderr as `DIALOG title: text [answer]`,
  questions are answered with No or Cancel.
- Use a temporary config, never the one of the user: set `APPDATA` to a
  temporary folder with an empty `bCNC` subfolder in it.
- Run the bCNC of this repository, not an installed one: set `PYTHONPATH` to
  the root of the repository.
- `unittests/screenshot/screenshot.py OUTPUT.png [files]` starts bCNC, saves a
  screenshot and quits. It sets `BCNC_UNATTENDED` itself.
- Run the tests with `cd unittests && python3 -m unittest discover -s cnc`
  (also `cam`, `integration`, `controller_tests`).
