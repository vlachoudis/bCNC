pip install pyinstaller
pip install --upgrade setuptools
set PYTHONPATH=.
pyinstaller --onefile --distpath . --hidden-import tkinter --collect-submodules fileformats --collect-submodules controllers --collect-submodules plugins --collect-all tkinter_gl --paths .;lib --icon bCNC.ico --name bCNC __main__.py
pause
