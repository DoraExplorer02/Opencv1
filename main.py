"""Productivity tracker.

    python main.py                     start tracker + desktop widget + tray icon
    python main.py track               run the tracker only (no widget)
    python main.py report [DATE]       build the OpenCV report image (DATE = YYYY-MM-DD)
    python main.py install-startup     start automatically when you log in to Windows
    python main.py uninstall-startup   stop starting automatically
"""
import ctypes
import json
import os
import queue
import sys
import threading
import winreg
from pathlib import Path

from report import build_report
from screen import ScreenWatcher
from tracker import Tracker

BASE = Path(__file__).resolve().parent
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "ProductivityTracker"


def load_config():
    cfg = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
    # Default outside OneDrive so screenshots never get synced to the cloud.
    data_dir = Path(cfg["data_dir"] or Path(os.environ["LOCALAPPDATA"]) / "ProductivityTracker")
    data_dir.mkdir(parents=True, exist_ok=True)
    return cfg, data_dir


def set_startup(enabled):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, f'"{pythonw}" "{BASE / "main.py"}"')
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


def already_running():
    """Named mutex so a second launch (e.g. startup + double-click) doesn't double-count time."""
    already_running.handle = ctypes.windll.kernel32.CreateMutexW(None, False, f"Local\\{APP_NAME}")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    cfg, data_dir = load_config()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "widget"

    if cmd in ("install-startup", "uninstall-startup"):
        set_startup(cmd == "install-startup")
        print(f"Auto-start {'enabled' if cmd == 'install-startup' else 'disabled'}.")
        return

    if cmd == "report":
        out = build_report(cfg, data_dir, sys.argv[2] if len(sys.argv) > 2 else None)
        print(f"Report saved to {out}")
        os.startfile(out)
        return

    if already_running():
        ctypes.windll.user32.MessageBoxW(None, "Productivity Tracker is already running.\n"
                                         "Look for the green icon in the system tray.", APP_NAME, 0x40)
        return

    stop, paused = threading.Event(), threading.Event()
    screen = ScreenWatcher()
    tracker = Tracker(cfg, data_dir, stop, paused, screen)
    tracker.start()
    if cmd == "track":
        print(f"Tracking... data in {data_dir}. Press Ctrl+C to stop.")
        try:
            while tracker.is_alive():
                tracker.join(1)
        except KeyboardInterrupt:
            stop.set()
        return

    from attention import AttentionMonitor
    from hotkeys import start_hotkeys
    from tray import start_tray
    from widget import Widget
    camera = AttentionMonitor(cfg, data_dir, stop, screen)
    camera.start()
    actions = queue.Queue()
    icon = start_tray(actions)
    start_hotkeys(actions)
    try:
        Widget(cfg, data_dir, on_quit=stop.set, actions=actions, paused=paused, camera=camera,
               screen=screen).run()
    finally:
        stop.set()
        icon.stop()
        tracker.join(10)


if __name__ == "__main__":
    main()
