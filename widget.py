"""Desktop widget: lives on the desktop (behind your apps), checks in with you each day,
runs focus sessions, keeps a task list, and pops up reminders when you drift."""
import ctypes
import datetime
import os
import queue
import random
import time
import tkinter as tk
import winsound
from ctypes import wintypes

from hotkeys import HOTKEYS
from insights import TIPS, insights
from report import build_report
from stats import (add_focus_session, add_task, app_label, count_focus_sessions, daily_percentages,
                   fmt_dur, get_goal, goal_streak, load_since, message_for, open_tasks, set_goal,
                   set_task_done, summarize)

BG, FG, MUTED, BTN, BTN_HOVER = "#1e1e24", "#ececec", "#9a9aa5", "#2c2c36", "#3c3c48"
GREEN, AMBER, RED, BLUE = "#4caf50", "#ffb300", "#eb4646", "#5aa0ff"
FONT = "Segoe UI"
WIDTH = 330

user32 = ctypes.windll.user32
user32.GetParent.restype = wintypes.HWND
user32.FindWindowW.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [ctypes.c_uint]
GWLP_HWNDPARENT = -8
HWND_TOP, HWND_BOTTOM = wintypes.HWND(0), wintypes.HWND(1)
SWP_NOSIZE_NOMOVE_NOACTIVATE = 0x0001 | 0x0002 | 0x0010
SW_SHOWNOACTIVATE = 4
DESKTOP_CLASSES = {"Progman", "WorkerW"}


def drifting(row):
    """Active on the PC but not doing productive work (idle/away doesn't count: you may be reading a book)."""
    return row[4] == "active" and row[3] != "productive"


user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.restype = wintypes.HWND
GA_ROOT = 2


def class_of(hwnd):
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, 64)
    return buf.value


def desktop_showing_at(x, y):
    """True if, at this point on screen, you'd be looking straight at the desktop wallpaper/icons."""
    hwnd = user32.WindowFromPoint(wintypes.POINT(x, y))
    return bool(hwnd) and class_of(user32.GetAncestor(hwnd, GA_ROOT)) in DESKTOP_CLASSES


class Widget:
    def __init__(self, cfg, data_dir, on_quit, actions: queue.Queue, paused, camera, screen):
        self.cfg, self.data_dir, self.on_quit = cfg, data_dir, on_quit
        self.actions, self.paused, self.camera, self.screen = actions, paused, camera, screen
        self.db_path = data_dir / "activity.db"
        self.rng = random.Random()
        now = time.time()
        self.last_reminder = self.last_break_reminder = now
        self.last_nudge = self.last_idle_nudge = self.last_away_nudge = self.last_sleepy_nudge = 0.0
        self.streak, self.streak_checked = 0, 0.0
        self.off_task_since, self.off_task_last, self.last_alarm_beep = None, 0.0, 0.0
        self._alarm_win = None
        self.message = None  # picked on the first refresh, once today's % is known
        self.tip, self.tip_changed = self.rng.choice(TIPS), now
        self.focus_start = self.focus_end = self.break_end = None
        self.summary_shown_day = None
        self.user_hidden = False
        self.peek_until = 0.0
        self.rows, self.rows_day = [], None
        self.summary = None
        self._toast_win = self._goal_dialog = self._task_dialog = None

        root = self.root = tk.Tk()
        root.title("Productivity")
        root.overrideredirect(True)
        root.configure(bg=BG)
        root.geometry(f"+{root.winfo_screenwidth() - WIDTH - 20}+40")
        root.bind("<ButtonPress-1>", self._start_drag)
        root.bind("<B1-Motion>", self._drag)
        # Click the widget, then: Enter = start/stop focus, or the same letters as the Ctrl+Alt shortcuts.
        root.bind("<Return>", lambda e: self.toggle_focus())
        root.bind("<Escape>", lambda e: self._send_to_back())
        for key, (action, _) in HOTKEYS.items():
            if action != "show":
                root.bind(f"<KeyPress-{key.lower()}>", lambda e, a=action: self._handle(a))
        self._build_ui()

        self.hwnd = self._get_hwnd()
        self._pin_to_desktop()
        self.refresh()
        self._tick()
        self.root.after(800, self.check_in)

    # ---- layout ------------------------------------------------------------
    def _label(self, parent, **kw):
        kw.setdefault("bg", BG)
        kw.setdefault("fg", FG)
        kw.setdefault("anchor", "w")
        kw.setdefault("justify", "left")
        return tk.Label(parent, **kw)

    def _link(self, parent, text, command):
        lbl = self._label(parent, text=text, fg=MUTED, font=(FONT, 9, "underline"), cursor="hand2")
        lbl.bind("<Button-1>", lambda e: command())
        return lbl

    def _build_ui(self):
        root = self.root
        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=12, pady=(10, 0))
        self.title = self._label(header, fg=MUTED, font=(FONT, 9))
        self.title.pack(side="left")
        self._link(header, "hide", self.hide).pack(side="right")
        self.paused_lbl = self._label(header, text="", fg=RED, font=(FONT, 9, "bold"))
        self.paused_lbl.pack(side="right", padx=8)
        self.cam_lbl = self._label(header, text="", fg=BLUE, font=(FONT, 8))
        self.cam_lbl.pack(side="right")

        self.goal_lbl = self._label(root, font=(FONT, 10, "bold"), wraplength=WIDTH - 24, cursor="hand2")
        self.goal_lbl.pack(fill="x", padx=12, pady=(6, 0))
        self.goal_lbl.bind("<Button-1>", lambda e: self.ask_goal())
        self.pct = self._label(root, font=(FONT, 22, "bold"))
        self.pct.pack(fill="x", padx=12)
        self.bar = tk.Canvas(root, width=WIDTH - 24, height=8, bg="#33333d", highlightthickness=0)
        self.bar.pack(padx=12, pady=(0, 6), anchor="w")
        self.session_lbl = self._label(root, font=(FONT, 11, "bold"), fg=BLUE)
        self.session_lbl.pack(fill="x", padx=12)
        self.body = self._label(root, font=(FONT, 9))
        self.body.pack(fill="x", padx=12, pady=(4, 0))

        tasks_header = tk.Frame(root, bg=BG)
        tasks_header.pack(fill="x", padx=12, pady=(8, 0))
        self._label(tasks_header, text="Tasks", font=(FONT, 9, "bold")).pack(side="left")
        self._link(tasks_header, "+ add", self.ask_task).pack(side="right")
        self.tasks_frame = tk.Frame(root, bg=BG)
        self.tasks_frame.pack(fill="x", padx=12)

        self.msg = self._label(root, fg=AMBER, font=(FONT, 9, "italic"), wraplength=WIDTH - 24)
        self.msg.pack(fill="x", padx=12, pady=(8, 0))
        self.tip_lbl = self._label(root, fg=MUTED, font=(FONT, 9), wraplength=WIDTH - 24)
        self.tip_lbl.pack(fill="x", padx=12, pady=(4, 6))

        toolbar = tk.Frame(root, bg=BG)
        toolbar.pack(fill="x", padx=10, pady=(2, 4))
        self.buttons = {}
        tools = [("Focus", self.toggle_focus), ("Break", self.start_break), ("+Task", self.ask_task),
                 ("Goal", self.ask_goal), ("Ideas", self.show_ideas), ("Links", self.show_links),
                 ("Graph", self.open_report), ("Camera", self.toggle_camera), ("Pause", self.toggle_pause),
                 ("Hide", self.hide)]
        for i, (name, cmd) in enumerate(tools):
            btn = tk.Label(toolbar, text=name, bg=BTN, fg=FG, font=(FONT, 9), pady=3, cursor="hand2")
            btn.grid(row=i // 5, column=i % 5, sticky="ew", padx=2, pady=2)
            btn.bind("<Button-1>", lambda e, c=cmd: c())
            btn.bind("<Enter>", lambda e, b=btn: b.config(bg=BTN_HOVER))
            btn.bind("<Leave>", lambda e, b=btn: b.config(bg=BTN))
            self.buttons[name] = btn
        for c in range(5):
            toolbar.columnconfigure(c, weight=1)

        keys = "  ".join(f"{k}" for k in HOTKEYS)
        self._label(root, text=f"Keyboard: Ctrl+Alt + {keys}", fg=MUTED, font=(FONT, 8)).pack(
            fill="x", padx=12, pady=(0, 10))

    def _render_tasks(self):
        for child in self.tasks_frame.winfo_children():
            child.destroy()
        tasks = open_tasks(self.db_path, datetime.date.today().isoformat())
        if not tasks:
            self._label(self.tasks_frame, text="   No tasks yet (Ctrl+Alt+T)", fg=MUTED,
                        font=(FONT, 9)).pack(fill="x")
        for task_id, text, done in tasks[:6]:
            lbl = self._label(self.tasks_frame, text=f"{'[x]' if done else '[  ]'}  {text[:40]}",
                              fg=MUTED if done else FG, cursor="hand2",
                              font=(FONT, 9, "overstrike") if done else (FONT, 9))
            lbl.pack(fill="x")
            lbl.bind("<Button-1>", lambda e, i=task_id, d=done: self._toggle_task(i, not d))

    def _toggle_task(self, task_id, done):
        set_task_done(self.db_path, task_id, done)
        self._render_tasks()
        if done:
            self.toast("Task done! One step closer. What's next?", GREEN)

    # ---- desktop placement -------------------------------------------------
    def _get_hwnd(self):
        self.root.update_idletasks()
        return user32.GetParent(self.root.winfo_id())

    def _pin_to_desktop(self):
        """Owned by the desktop window, so it stays behind normal apps."""
        progman = user32.FindWindowW("Progman", None)
        if progman:
            user32.SetWindowLongPtrW(self.hwnd, GWLP_HWNDPARENT, progman)
        self._send_to_back()

    def _send_to_back(self):
        user32.SetWindowPos(self.hwnd, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOSIZE_NOMOVE_NOACTIVATE)

    def _keep_on_desktop(self):
        """If the desktop itself is what's showing where the widget sits (Win+D, every app minimised),
        the widget has been hidden or pushed under it, so bring it back."""
        if self.user_hidden:
            return
        r = self.root
        x, y = r.winfo_rootx(), r.winfo_rooty()
        w, h = r.winfo_width(), r.winfo_height()
        hidden = not user32.IsWindowVisible(self.hwnd) or user32.IsIconic(self.hwnd)
        if hidden or desktop_showing_at(x + w // 2, y + h // 2) or desktop_showing_at(x + 20, y + 20):
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(self.hwnd, HWND_TOP, 0, 0, 0, 0, SWP_NOSIZE_NOMOVE_NOACTIVATE)

    def _start_drag(self, e):
        self.root.focus_force()  # so the keyboard shortcuts above work after a click
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def show(self):
        """Bring the widget in front of your apps for a few seconds (Ctrl+Alt+W)."""
        self.user_hidden = False
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.peek_until = time.time() + 10

    def hide(self):
        self.user_hidden = True
        self.root.withdraw()
        self.toast("Still tracking in the background.\nCtrl+Alt+W or the tray icon brings the widget back.")

    def toggle(self):
        self.hide() if not self.user_hidden else self.show()

    def quit(self):
        self.on_quit()
        self.root.destroy()

    # ---- toolbar actions ---------------------------------------------------
    def toggle_focus(self):
        now = time.time()
        if self.focus_end:
            self.toast(f"Focus session stopped after {int((now - self.focus_start) / 60)} min.\n"
                       "Press Ctrl+Alt+F when you're ready to go again.")
            self.focus_start = self.focus_end = None
        else:
            minutes = self.cfg["focus_minutes"]
            self.break_end = None
            self.focus_start, self.focus_end = now, now + minutes * 60
            goal = get_goal(self.db_path, datetime.date.today().isoformat())
            self.toast(f"Focus session started: {minutes} min.\nGoal: {goal[0] if goal else 'your top task'}\n"
                       "Phone away, distractions closed. You've got this!", GREEN)
        self._update_session()

    def start_break(self, minutes=None):
        minutes = minutes or self.cfg["break_minutes"]
        self.focus_start = self.focus_end = None
        self.break_end = time.time() + minutes * 60
        self.last_break_reminder = time.time()
        self.toast(f"{minutes}-minute break. Stand up, stretch, drink water, rest your eyes.\n"
                   "Drift alerts are off until the break ends.", BLUE)
        self._update_session()

    def toggle_pause(self):
        if self.paused.is_set():
            self.paused.clear()
            self.toast("Tracking resumed.", GREEN)
        else:
            self.paused.set()
            self.toast("Tracking paused. Nothing is recorded until you resume (Ctrl+Alt+P).")
        self.paused_lbl.config(text="PAUSED" if self.paused.is_set() else "")
        self.buttons["Pause"].config(text="Resume" if self.paused.is_set() else "Pause")

    def toggle_camera(self):
        on = not self.camera.enabled.is_set()
        self.camera.set_enabled(on)
        self.buttons["Camera"].config(fg=GREEN if on else FG)
        if on:
            self.toast(f"Camera check on. Every {self.cfg['camera_interval_sec'] // 60} min OpenCV checks if you're at the "
                       "screen and facing it.\nNothing is saved or uploaded. The camera light blinks on each check.\n"
                       "Turn off any time: Ctrl+Alt+C.", BLUE)
        else:
            self.toast("Camera check off.")

    def show_ideas(self):
        today = datetime.date.today().isoformat()
        goal = get_goal(self.db_path, today)
        ideas = insights(self.rows, self.summary, goal[1] if goal else self.cfg["daily_focus_hours"],
                         count_focus_sessions(self.db_path, today), self.cfg["sample_interval_sec"])
        ideas.append("Tip: " + self.rng.choice(TIPS))
        self.toast("Ideas for you:\n\n" + "\n\n".join(f"- {i}" for i in ideas), BLUE)

    def show_links(self):
        menu = tk.Menu(self.root, tearoff=0)
        for name, target in self.cfg.get("links", {}).items():
            menu.add_command(label=name, command=lambda t=target: os.startfile(os.path.expandvars(t)))
        btn = self.buttons["Links"]
        menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())

    def open_report(self):
        os.startfile(build_report(self.cfg, self.data_dir))

    # ---- dialogs and pop-ups -----------------------------------------------
    def toast(self, text, color=AMBER, beep=False, sticky=False):
        """Pop-up in the bottom-right corner, above other windows. Sticky ones wait for "Got it"."""
        if self._toast_win is not None and self._toast_win.winfo_exists():
            self._toast_win.destroy()
        t = self._toast_win = tk.Toplevel(self.root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(bg=color)
        tk.Label(t, text=text, bg=color, fg="black", font=(FONT, 10, "bold"),
                 wraplength=340, justify="left", padx=14, pady=10).pack(anchor="w")
        alert = sticky or beep
        ok = tk.Label(t, text="Got it  (Enter)" if alert else "Got it", bg=color, fg="black",
                      font=(FONT, 9, "underline"), cursor="hand2", padx=14)
        ok.pack(anchor="e", pady=(0, 8))
        ok.bind("<Button-1>", lambda e: t.destroy())
        if alert:  # alerts grab the keyboard so Enter/Esc dismisses them
            t.bind("<Return>", lambda e: t.destroy())
            t.bind("<Escape>", lambda e: t.destroy())
            t.after(100, t.focus_force)
        t.update_idletasks()
        w, h = t.winfo_reqwidth(), t.winfo_reqheight()
        t.geometry(f"+{t.winfo_screenwidth() - w - 20}+{t.winfo_screenheight() - h - 70}")
        if beep:
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        if not sticky:
            t.after(25000, lambda: t.winfo_exists() and t.destroy())

    def _dialog(self, title):
        d = tk.Toplevel(self.root)
        d.title(title)
        d.configure(bg=BG, padx=20, pady=16)
        d.resizable(False, False)
        d.attributes("-topmost", True)
        d.bind("<Escape>", lambda e: d.destroy())
        return d

    def _show_dialog(self, d, entry):
        d.update_idletasks()
        d.geometry(f"+{(d.winfo_screenwidth() - d.winfo_reqwidth()) // 2}"
                   f"+{(d.winfo_screenheight() - d.winfo_reqheight()) // 3}")
        d.lift()
        d.focus_force()
        d.after(150, entry.focus_force)

    def check_in(self):
        """The first thing on start-up: ask for today's goal, or welcome you back."""
        goal = get_goal(self.db_path, datetime.date.today().isoformat())
        if goal is None:
            self.ask_goal()
            return
        self.toast(f"Welcome back! Today's goal: {goal[0]}\n"
                   f"Focused so far: {fmt_dur(self.summary['totals']['productive'])} of {goal[1]:g}h.\n"
                   "Press Ctrl+Alt+F to start a focus session.")

    def ask_goal(self):
        if self._goal_dialog is not None and self._goal_dialog.winfo_exists():
            self._goal_dialog.lift()
            return
        today = datetime.date.today().isoformat()
        current = get_goal(self.db_path, today)
        hour = datetime.datetime.now().hour
        greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"

        d = self._goal_dialog = self._dialog("Daily check-in")
        tk.Label(d, text=f"{greeting}!", bg=BG, fg=FG, font=(FONT, 16, "bold")).pack(anchor="w")
        tk.Label(d, text="What do you want to focus on today?", bg=BG, fg=FG,
                 font=(FONT, 10)).pack(anchor="w", pady=(6, 4))
        entry = tk.Entry(d, width=42, font=(FONT, 11))
        entry.insert(0, current[0] if current else "")
        entry.pack(anchor="w")
        tk.Label(d, text="How many hours of focused work?", bg=BG, fg=FG,
                 font=(FONT, 10)).pack(anchor="w", pady=(10, 4))
        hours = tk.Spinbox(d, from_=0.5, to=14, increment=0.5, width=6, font=(FONT, 11))
        hours.delete(0, "end")
        hours.insert(0, f"{current[1] if current else self.cfg['daily_focus_hours']:g}")
        hours.pack(anchor="w")

        def save(_=None):
            text = entry.get().strip() or "Stay focused"
            try:
                h = max(0.5, float(hours.get()))
            except ValueError:
                h = self.cfg["daily_focus_hours"]
            set_goal(self.db_path, today, text, h)
            d.destroy()
            self.refresh(schedule=False)
            self.toast(f"Goal locked in: {text} ({h:g}h).\n"
                       "Add your tasks with Ctrl+Alt+T, then start a focus session with Ctrl+Alt+F.\n"
                       "Go become a better version of yourself!", GREEN)

        tk.Button(d, text="Let's go  (Enter)", command=save, bg=GREEN, fg="black", font=(FONT, 10, "bold"),
                  relief="flat", padx=16, pady=4).pack(anchor="e", pady=(14, 0))
        d.bind("<Return>", save)
        self._show_dialog(d, entry)

    def ask_task(self):
        if self._task_dialog is not None and self._task_dialog.winfo_exists():
            self._task_dialog.lift()
            return
        d = self._task_dialog = self._dialog("Add task")
        tk.Label(d, text="New task (Enter to add, Esc to close)", bg=BG, fg=FG,
                 font=(FONT, 10)).pack(anchor="w", pady=(0, 4))
        entry = tk.Entry(d, width=42, font=(FONT, 11))
        entry.pack(anchor="w")
        added = self._label(d, text="", fg=GREEN, font=(FONT, 9))
        added.pack(anchor="w", pady=(6, 0))

        def save(_=None):
            text = entry.get().strip()
            if text:
                add_task(self.db_path, datetime.date.today().isoformat(), text)
                entry.delete(0, "end")
                added.config(text=f"Added: {text}")
                self._render_tasks()

        d.bind("<Return>", save)
        self._show_dialog(d, entry)

    # ---- timers and periodic updates --------------------------------------
    def _handle(self, action):
        if isinstance(action, tuple):  # ("notify", text) from a background thread
            self.toast(action[1])
            return
        {"show": self.show, "toggle": self.toggle, "focus": self.toggle_focus, "break": self.start_break,
         "task": self.ask_task, "goal": self.ask_goal, "ideas": self.show_ideas,
         "report": self.open_report, "pause": self.toggle_pause, "camera": self.toggle_camera,
         "quit": self.quit}[action]()

    def _update_session(self):
        now = time.time()
        if self.focus_end:
            left = max(0, self.focus_end - now)
            self.session_lbl.config(text=f"Focus session: {int(left // 60):02d}:{int(left % 60):02d} left",
                                    fg=GREEN)
        elif self.break_end:
            left = max(0, self.break_end - now)
            self.session_lbl.config(text=f"Break: {int(left // 60):02d}:{int(left % 60):02d} left", fg=BLUE)
        else:
            self.session_lbl.config(text="No focus session (Ctrl+Alt+F to start)", fg=MUTED)

    def _tick(self):
        """Runs twice a second: keyboard/tray actions, timers, desktop visibility."""
        try:
            while True:
                action = self.actions.get_nowait()
                self._handle(action)
                if action == "quit":
                    return
        except queue.Empty:
            pass

        now = time.time()
        if self.focus_end and now >= self.focus_end:
            add_focus_session(self.db_path, self.focus_start, self.cfg["focus_minutes"])
            n = count_focus_sessions(self.db_path, datetime.date.today().isoformat())
            winsound.MessageBeep(winsound.MB_OK)
            self.start_break()
            self.toast(f"Focus session done! That's {n} today.\n"
                       f"Take a {self.cfg['break_minutes']}-minute break, you earned it.", GREEN)
        if self.break_end and now >= self.break_end:
            self.break_end = None
            winsound.MessageBeep(winsound.MB_OK)
            self.toast("Break's over. Ready for the next focus session?\nPress Ctrl+Alt+F to start.", BLUE)
        if self.peek_until and now >= self.peek_until:
            self.peek_until = 0.0
            self.root.attributes("-topmost", False)
            self._send_to_back()
        self._update_session()
        self._keep_on_desktop()
        self._beep_alarm(now)
        self.root.after(500, self._tick)

    def _beep_alarm(self, now):
        """Keep beeping while the off-task alarm is up. Stops when you dismiss it (Enter), get back to work,
        pause tracking, or the screen turns off / locks."""
        if self._alarm_win is None:
            return
        if not self._alarm_win.winfo_exists():
            self._alarm_win = None
        elif self.off_task_since is None or self.paused.is_set() or not self.screen.is_on():
            self._alarm_win.destroy()
            self._alarm_win = None
        elif now - self.last_alarm_beep >= self.cfg["alarm_beep_every_sec"]:
            winsound.MessageBeep(winsound.MB_ICONHAND)
            self.last_alarm_beep = now

    def _check_off_task(self, rows, current, now):
        """On your phone (camera) or on distracting apps for too long: raise a beeping alarm.
        Never while the screen is off or locked. Returns True while the alarm is up."""
        cfg = self.cfg
        on_phone = self.camera.phone_seen_recently()
        if self.screen.is_on() and not self.break_end and (on_phone or (rows and drifting(rows[-1]))):
            self.off_task_last = now
            self.off_task_since = self.off_task_since or now
        elif now - self.off_task_last > cfg["off_task_grace_minutes"] * 60:
            self.off_task_since = None  # back on task (or the screen was off) for a while: start over
        if self._alarm_win is not None and self._alarm_win.winfo_exists():
            return True
        if self.off_task_since and now - self.off_task_since >= cfg["off_task_alarm_minutes"] * 60:
            doing = "on your phone" if on_phone else f"on {current}"
            self.toast(f"You've been off task for {int((now - self.off_task_since) / 60)} minutes, mostly {doing}.\n"
                       "This alarm keeps beeping until you get back to work or press Enter.\n"
                       "Put the phone away and start a focus session (Ctrl+Alt+F).", RED, sticky=True)
            self._alarm_win = self._toast_win
            self.off_task_since = now  # after you dismiss it, the next alarm is another full stretch away
            return True
        return False

    def _streak_minutes(self, rows, keep):
        """Minutes of the current unbroken run of samples where keep(row) is true."""
        if not rows or not keep(rows[-1]):
            return 0
        start = rows[-1][0]
        for row in reversed(rows):
            if not keep(row) or start - row[0] > self.cfg["sample_interval_sec"] * 3:
                break
            start = row[0]
        return (rows[-1][0] - start) / 60

    def _load_rows(self, day):
        if day != self.rows_day:
            self.rows, self.rows_day = [], day
            self._render_tasks()
        after = self.rows[-1][0] if self.rows else 0
        self.rows.extend(load_since(self.db_path, day, after))
        return self.rows

    def refresh(self, schedule=True):
        cfg, now = self.cfg, time.time()
        pct_goal = cfg["daily_goal_percent"]
        today = datetime.date.today()
        rows = self._load_rows(today.isoformat())
        s = self.summary = summarize(rows, cfg["sample_interval_sec"], cfg["neutral_weight"])
        t, pct = s["totals"], s["percent"]
        goal = get_goal(self.db_path, today.isoformat())
        goal_text, goal_hours = goal if goal else (None, cfg["daily_focus_hours"])

        if now - self.streak_checked > 600:
            self.streak = goal_streak(
                daily_percentages(self.db_path, cfg["sample_interval_sec"], cfg["neutral_weight"]), pct_goal)
            self.streak_checked = now
        if now - self.tip_changed > 300:
            self.tip, self.tip_changed = self.rng.choice(TIPS), now

        color = GREEN if pct >= pct_goal else AMBER if pct >= pct_goal - 20 else RED
        self.title.config(text=f"Today - {today:%a %d %b}")
        self.goal_lbl.config(text=f"Goal: {goal_text}" if goal_text else "Goal: not set (click or Ctrl+Alt+G)")
        self.pct.config(text=f"{pct:.0f}%  productive", fg=color)
        bar_w = WIDTH - 24
        self.bar.delete("all")
        self.bar.create_rectangle(0, 0, int(bar_w * min(pct, 100) / 100), 8, fill=color, width=0)
        self.bar.create_line(int(bar_w * pct_goal / 100), 0, int(bar_w * pct_goal / 100), 8, fill=FG)

        current = app_label(rows[-1][1], rows[-1][2]) if rows else "-"
        top = "\n".join(f"   {app[:26]:<26} {fmt_dur(sec)}" for app, sec in s["apps"].most_common(3))
        self.body.config(text=(
            f"Focused {fmt_dur(t['productive'])} of {goal_hours:g}h  |  "
            f"Distracted {fmt_dur(t['distracting'])}\n"
            f"Neutral {fmt_dur(t['neutral'])}  |  Idle {fmt_dur(t['idle'])}  |  "
            f"Away/off {fmt_dur(t['away'] + t['off'])}\n"
            f"Goal streak: {self.streak} day{'s' if self.streak != 1 else ''}  |  Now: {current[:22]}\n"
            f"Top apps:\n{top or '   (collecting data...)'}"
        ))
        self.tip_lbl.config(text=f"Tip: {self.tip}")
        self.cam_lbl.config(text=self.camera.status())
        self.buttons["Camera"].config(fg=GREEN if self.camera.enabled.is_set() else FG)

        if self.message is None:
            self.message = message_for(pct, pct_goal, self.rng)
        checking_in = self._goal_dialog is not None and self._goal_dialog.winfo_exists()
        if schedule and not checking_in and not self.paused.is_set():
            self._notify(rows, pct, goal_text, current)
        self.msg.config(text=self.message)
        if schedule:
            self.root.after(5000, self.refresh)

    def _notify(self, rows, pct, goal_text, current):
        cfg, now = self.cfg, time.time()
        pct_goal = cfg["daily_goal_percent"]
        if self._check_off_task(rows, current, now) or self.break_end:
            return

        drift = self._streak_minutes(rows, drifting)
        if self.focus_end:
            drift = min(drift, (now - self.focus_start) / 60)
            limit = cfg["focus_drift_nudge_minutes"]
        else:
            limit = cfg["drift_nudge_minutes"]
        if drift >= limit and now - self.last_nudge >= limit * 60:
            where = "You're in a focus session, but you've" if self.focus_end else "Hey! You've"
            self.toast(f"{where} drifted from your goal for {int(drift)} minutes.\n"
                       f"Goal: {goal_text or 'your work'}\nRight now: {current}\n\n"
                       "Focus now - become the better version of yourself.", RED, beep=True)
            self.last_nudge = now
            return

        # Nothing happening on the PC: no typing, no scrolling, screen not changing.
        goal_line = f"Back to: {goal_text}" if goal_text else "Back to your goal."
        idle = self._streak_minutes(rows, lambda r: r[4] == "idle" or (
            r[4] == "away" and r[1].lower() not in ("lockapp.exe", "logonui.exe")))  # locked = you meant to leave
        if idle:
            idle += cfg["idle_threshold_sec"] / 60  # input had already stopped before "idle" kicked in
        cam_on = self.camera.enabled.is_set() and self.camera.history
        no_face = self.camera.minutes_without_face()
        if cam_on and no_face >= cfg["desk_away_nudge_minutes"] and idle:
            if now - self.last_away_nudge >= cfg["desk_away_nudge_minutes"] * 60:
                self.toast(f"No one at the screen for {int(no_face)} min and the laptop is just sitting open.\n"
                           "Reading notes or a book? Great, keep going!\n"
                           f"On your phone or wandered off? {goal_line}\nRestart with Ctrl+Alt+F.",
                           RED, beep=True, sticky=True)
                self.last_away_nudge = now
            return
        if idle >= cfg["idle_nudge_minutes"] and now - self.last_idle_nudge >= cfg["idle_nudge_minutes"] * 60:
            if cam_on and self.camera.face_present():
                text = (f"You're looking at the screen but nothing has happened for {int(idle)} min: "
                        "no typing, no scrolling.\nZoning out? Stand up for 30 seconds, then pick one small task.\n"
                        f"{goal_line}")
            else:
                text = (f"No typing or scrolling for {int(idle)} min, the screen is just open.\n"
                        "Studying from a book or notes? Great, keep going!\n"
                        f"If not, this is your nudge. {goal_line}")
            self.toast(text, RED, beep=True, sticky=True)
            self.last_idle_nudge = now
            return

        if (self.camera.eyes_closed_samples() >= cfg["sleepy_checks"]
                and now - self.last_sleepy_nudge >= 15 * 60):
            self.toast("You look tired: your eyes seem closed in the last few camera checks.\n"
                       "Splash some water on your face, walk for 5 minutes, or take a short break (Ctrl+Alt+B).",
                       BLUE, beep=True)
            self.last_sleepy_nudge = now
            return

        working =self._streak_minutes(rows, lambda r: r[4] == "active")
        if (not self.focus_end and working >= cfg["break_reminder_minutes"]
                and now - self.last_break_reminder >= cfg["break_reminder_minutes"] * 60):
            self.toast(f"You've been at the screen for {int(working)} minutes straight.\n"
                       "Take a 5-minute break: stand up, stretch, drink water, look 20 feet away.\n"
                       "Press Ctrl+Alt+B to start a break.", BLUE)
            self.last_break_reminder = now
            return

        today = datetime.date.today().isoformat()
        hh, mm = map(int, cfg["daily_summary_time"].split(":"))
        if self.summary_shown_day != today and datetime.datetime.now().time() >= datetime.time(hh, mm) and rows:
            self.summary_shown_day = today
            goal = get_goal(self.db_path, today)
            ideas = insights(rows, self.summary, goal[1] if goal else cfg["daily_focus_hours"],
                             count_focus_sessions(self.db_path, today), cfg["sample_interval_sec"])
            verdict = "Great day!" if pct >= pct_goal else "Tomorrow is a fresh start - you can push more."
            self.toast(f"End of day: {pct:.0f}% productive. {verdict}\n\n" + "\n".join(f"- {i}" for i in ideas[:3])
                       + "\n\nPlan tomorrow: add your top 3 tasks now (Ctrl+Alt+T).", BLUE)
            return

        if now - self.last_reminder >= cfg["reminder_minutes"] * 60:
            self.message = message_for(pct, pct_goal, self.rng)
            self.toast(f"Productivity so far: {pct:.0f}% (goal {pct_goal}%)\n{self.message}")
            self.last_reminder = now

    def run(self):
        self.root.mainloop()
