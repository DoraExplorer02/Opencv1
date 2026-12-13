"""Background sampler: records the active window, idle state and screen activity."""
import ctypes
import ctypes.wintypes
import datetime
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import cv2
import mss
import numpy as np
import psutil

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
kernel32.GetTickCount.restype = ctypes.c_uint

LOCK_PROCESSES = {"lockapp.exe", "logonui.exe"}


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def seconds_since_input():
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def active_window():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "unknown", ""
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    pid = ctypes.wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        process = psutil.Process(pid.value).name()
    except (psutil.Error, ValueError):
        process = "unknown"
    return process, buf.value


def classify(process, title, categories):
    text = f"{process} {title}".lower()
    if any(k in text for k in categories.get("allow", [])):  # e.g. a study video on YouTube
        return "productive"
    for category in ("distracting", "productive"):
        if any(k in text for k in categories.get(category, [])):
            return category
    return "neutral"


def init_db(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS samples (
            ts REAL, day TEXT, process TEXT, title TEXT,
            category TEXT, state TEXT, screen_change REAL)"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_day ON samples(day, ts)")
    conn.commit()
    return conn


def cleanup_screenshots(shots_dir, keep_days):
    cutoff = datetime.date.today() - datetime.timedelta(days=keep_days)
    for folder in shots_dir.glob("*"):
        try:
            if datetime.date.fromisoformat(folder.name) < cutoff:
                shutil.rmtree(folder, ignore_errors=True)
        except ValueError:
            continue


class Tracker(threading.Thread):
    def __init__(self, cfg, data_dir: Path, stop_event: threading.Event, paused: threading.Event = None,
                 screen=None):
        super().__init__(daemon=True)
        self.cfg, self.screen = cfg, screen
        self.db_path = data_dir / "activity.db"
        self.shots_dir = data_dir / "screenshots"
        self.stop_event = stop_event
        self.paused = paused or threading.Event()

    def _grab(self, sct):
        """Return (small gray frame for motion detection, full BGR frame) or (None, None)."""
        try:
            raw = np.array(sct.grab(sct.monitors[1]))
        except Exception:
            return None, None  # e.g. secure desktop while locked
        bgr = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)
        small = cv2.resize(bgr, (320, int(320 * bgr.shape[0] / bgr.shape[1])))
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        return gray, bgr

    def _save_screenshot(self, bgr, now):
        folder = self.shots_dir / now.date().isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        width = self.cfg["screenshot_width"]
        thumb = cv2.resize(bgr, (width, int(width * bgr.shape[0] / bgr.shape[1])), interpolation=cv2.INTER_AREA)
        cv2.imwrite(str(folder / f"{now:%H%M%S}.jpg"), thumb, [cv2.IMWRITE_JPEG_QUALITY, 60])

    def run(self):
        cfg = self.cfg
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        cleanup_screenshots(self.shots_dir, cfg["screenshot_retention_days"])
        conn = init_db(self.db_path)
        prev, last_shot = None, 0.0
        with getattr(mss, "MSS", mss.mss)() as sct:
            while not self.stop_event.is_set():
                if self.paused.is_set():  # nothing is recorded; shows up as "off" time
                    prev = None
                    self.stop_event.wait(1)
                    continue
                t = time.time()
                process, title = active_window()
                gray, bgr = self._grab(sct)
                change = 0.0
                if gray is not None and prev is not None and gray.shape == prev.shape:
                    change = float(cv2.absdiff(gray, prev).mean())
                prev = gray

                idle = seconds_since_input()
                if process.lower() in LOCK_PROCESSES or idle >= cfg["away_threshold_sec"]:
                    state = "away"
                elif idle < cfg["idle_threshold_sec"] or change > cfg["screen_change_threshold"]:
                    state = "active"
                else:
                    state = "idle"

                now = datetime.datetime.fromtimestamp(t)
                conn.execute(
                    "INSERT INTO samples VALUES (?,?,?,?,?,?,?)",
                    (t, now.date().isoformat(), process, title,
                     classify(process, title, cfg["categories"]), state, change),
                )
                conn.commit()

                screen_on = self.screen is None or self.screen.is_on()
                if (cfg["save_screenshots"] and bgr is not None and state == "active" and screen_on
                        and t - last_shot >= cfg["screenshot_every_sec"]):
                    self._save_screenshot(bgr, now)
                    last_shot = t

                self.stop_event.wait(max(0.5, cfg["sample_interval_sec"] - (time.time() - t)))
        conn.close()
