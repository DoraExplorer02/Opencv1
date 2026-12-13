# Productivity Tracker (OpenCV + Windows)

A desktop widget that tracks what you do on Windows all day, works out a productivity
percentage, checks in with you every morning, runs focus sessions, and nudges you when you drift.

## Opening it
- **Desktop shortcut:** double-click **Productivity Tracker** on your desktop (or `start_widget.bat`).
- **Already running?** Press `Ctrl+Alt+W`, or click the green icon in the system tray (bottom-right, maybe under `^`).
- **Start automatically at login:** `.venv\Scripts\python.exe main.py install-startup` (undo with `uninstall-startup`).

The widget lives on the desktop: it sits behind your apps and shows whenever you're looking at
the desktop (Win+D or all windows minimised). Drag it to move it.

## Keyboard
Global shortcuts (work from any app), all `Ctrl+Alt + key`:

| key | action |
|---|---|
| W | show the widget in front for 10 s |
| F | start / stop a focus session |
| B | take a break |
| T | add a task |
| G | set today's goal |
| I | productivity ideas for you |
| R | today's graph |
| C | camera check on / off |
| P | pause / resume tracking |

After clicking the widget: **Enter** starts/stops a focus session, the same letters work without
Ctrl+Alt, **Esc** sends it back. In dialogs, **Enter** saves and **Esc** closes. Alert pop-ups close with **Enter**.

## Notifications
- **Drift:** 10 min on non-productive apps (2 min during a focus session), e.g. watching YouTube.
- **Doing nothing:** no typing or scrolling for 5+ min with the screen just open.
- **Camera (optional):** not at the screen, staring without doing anything, or eyes closing.
- **Off-task alarm:** 30 min on your phone (seen by the camera) or on distracting apps. It keeps
  beeping every 3 s until you get back to work or press Enter. It never goes off while the screen
  is off, asleep or locked, during a break, or while tracking is paused.
- **Break reminder:** after 60 min straight at the screen.
- **Hourly** progress, plus an **end-of-day summary** at 21:00 with ideas for tomorrow.

## Camera check (off by default)
Turn on with the **Camera** button or `Ctrl+Alt+C`. Every minute (while the screen is on) it briefly opens the webcam, uses
OpenCV's face and eye detectors to see if you're at the screen, facing it, with eyes open, and a
pre-trained YOLOv4-tiny model to spot a phone in your hand, then releases the camera. Frames are
never saved or uploaded. The phone model (~24 MB) downloads once into
`%LOCALAPPDATA%\ProductivityTracker\models`. Limits: the phone only counts if the webcam can see
it (a phone held low in your lap is out of frame), and the eye check is rough in low light.

## Graph
**Graph** (or `Ctrl+Alt+R`) opens an image with today's 24-hour timeline, time per category,
top apps, and your last 7 days against your goal.

## How tracking works
Every 5 s: active app + window title (Windows API), keyboard/mouse idle time, and whether the
screen is changing (OpenCV frame difference). Apps are classified with the keyword lists in
`config.json`; `allow` keywords (e.g. "study", "lecture") always count as productive.
**Productivity % = (productive + 0.5 x neutral) / active time.**

## Privacy
All data stays on this PC in `%LOCALAPPDATA%\ProductivityTracker` (outside OneDrive).
Screenshots are small, taken once a minute while you're active, kept 3 days, and can be turned off with `"save_screenshots": false`.

## Setup on a new machine
```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```
