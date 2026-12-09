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

from single_instance import acquire_instance


def watch_activation(root, app, instance):
    if app.closing:
        return
    try:
        if instance.activation_pending():
            app.restore_existing_instance()
    except OSError as exc:
        app.record_error('Window activation', str(exc))
    if not app.closing:
        root.after(150, watch_activation, root, app, instance)


def main():
    # Acquire before creating a Tk window or touching the project's data.
    instance = acquire_instance()
    try:
        if not instance.primary:
            return
        import tkinter as tk
        from app_paths import ensure_project_dirs
        from contact_manager import App
        ensure_project_dirs()
        root = tk.Tk()
        app = App(root)
        root.after(150, watch_activation, root, app, instance)
        root.mainloop()
    finally:
        instance.close()


if __name__ == '__main__':
    main()
