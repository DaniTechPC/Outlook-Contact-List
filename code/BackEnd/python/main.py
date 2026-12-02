"""Application entry point; demo and live use the same UI."""
import sys
from pathlib import Path

# Names starting with @ cannot be ordinary Python package identifiers.
# In source mode, add the exact functional language directories to the path.
# The build supplies those same paths to PyInstaller for frozen mode.
if not getattr(sys, 'frozen', False):
    code = Path(__file__).resolve().parents[2]
    for folder in ('FrontEnd', '@ContactSyncing', '@CallForwarding'):
        sys.path.insert(0, str(code / folder / 'python'))

import tkinter as tk
from app_paths import ensure_project_dirs
from contact_manager import App


def main():
    ensure_project_dirs()
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
