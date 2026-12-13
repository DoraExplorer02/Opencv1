"""Global Ctrl+Alt+<key> shortcuts that work from any app."""
import ctypes
import threading
from ctypes import wintypes

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
WM_HOTKEY = 0x0312

HOTKEYS = {
    "W": ("show", "show widget"),
    "F": ("focus", "start/stop focus session"),
    "B": ("break", "take a break"),
    "T": ("task", "add a task"),
    "G": ("goal", "set today's goal"),
    "I": ("ideas", "productivity ideas"),
    "R": ("report", "open today's graph"),
    "C": ("camera", "camera check on/off"),
    "P": ("pause", "pause/resume tracking"),
}


def start_hotkeys(actions):
    """Register the hotkeys on a background thread; each press posts its action to the queue."""
    def run():
        user32 = ctypes.windll.user32
        ids, failed = {}, []
        for i, (key, (action, _)) in enumerate(HOTKEYS.items(), start=1):
            if user32.RegisterHotKey(None, i, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord(key)):
                ids[i] = action
            else:
                failed.append(f"Ctrl+Alt+{key}")
        if failed:
            actions.put(("notify", "These shortcuts are used by another app: " + ", ".join(failed)))
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in ids:
                actions.put(ids[msg.wParam])

    threading.Thread(target=run, daemon=True).start()
