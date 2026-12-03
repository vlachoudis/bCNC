pip install pyinstaller
pip install --upgrade setuptools
set PYTHONPATH=bCNC
pyinstaller --onefile --distpath . --hidden-import tkinter --collect-submodules fileformats --collect-submodules controllers --collect-submodules plugins --collect-all tkinter_gl --paths bCNC --icon bCNC/bCNC.ico --name bCNC bCNC.py
pause
