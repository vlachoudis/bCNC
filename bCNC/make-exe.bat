pip2 install pyinstaller
pip2 install --upgrade setuptools
set PYTHONPATH=.
pyinstaller --onefile --distpath . --hidden-import tkinter --collect-submodules fileformats --collect-submodules controllers --paths .;lib;plugins --icon bCNC.ico --name bCNC __main__.py
pause
