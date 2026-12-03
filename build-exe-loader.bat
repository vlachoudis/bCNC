pip2 install pyinstaller
pip2 install --upgrade setuptools
set PYTHONPATH=bCNC
pyinstaller --onefile --distpath . --hidden-import tkinter --collect-submodules fileformats --paths bCNC --icon bCNC/bCNC.ico --name bCNC bCNC.py
pause
