"""Draws a daily summary image with OpenCV."""
import datetime
import random

import cv2
import numpy as np

from stats import daily_percentages, fmt_dur, load_day, message_for, summarize

BG = (28, 24, 24)
TEXT = (235, 235, 235)
MUTED = (160, 160, 160)
COLORS = {  # BGR
    "productive": (80, 175, 76),
    "neutral": (170, 150, 120),
    "distracting": (60, 70, 235),
    "idle": (0, 180, 255),
    "away": (120, 120, 120),
    "off": (75, 75, 75),
}
FONT = cv2.FONT_HERSHEY_SIMPLEX


def _text(img, s, org, scale=0.55, color=TEXT, thick=1):
    s = s.encode("ascii", "replace").decode()
    cv2.putText(img, s, org, FONT, scale, color, thick, cv2.LINE_AA)


def build_report(cfg, data_dir, day=None):
    day = day or datetime.date.today().isoformat()
    rows = load_day(data_dir / "activity.db", day)
    s = summarize(rows, cfg["sample_interval_sec"], cfg["neutral_weight"])
    goal = cfg["daily_goal_percent"]

    W, H = 1100, 940
    img = np.full((H, W, 3), BG, np.uint8)
    _text(img, f"Daily productivity report - {day}", (40, 50), 0.9, TEXT, 2)

    pct = s["percent"]
    pct_color = COLORS["productive"] if pct >= goal else COLORS["idle"] if pct >= goal - 20 else COLORS["distracting"]
    _text(img, f"{pct:.0f}%", (40, 125), 2.0, pct_color, 4)
    _text(img, f"productivity (goal {goal}%)", (215, 100), 0.6, MUTED)
    _text(img, f"Active {fmt_dur(s['active'])}   Idle {fmt_dur(s['totals']['idle'])}   "
               f"Away {fmt_dur(s['totals']['away'])}   Off/not tracked {fmt_dur(s['totals']['off'])}",
          (215, 128), 0.55, TEXT)

    # 24h timeline
    x0, x1, y0, y1 = 40, W - 40, 175, 215
    cv2.rectangle(img, (x0, y0), (x1, y1), (45, 40, 40), -1)
    day_start = datetime.datetime.fromisoformat(day).timestamp()
    px = (x1 - x0) / 86400
    for ts, dur, kind in s["timeline"]:
        a = x0 + int((ts - day_start) * px)
        b = x0 + int((ts + dur - day_start) * px)
        cv2.rectangle(img, (max(a, x0), y0), (min(max(b, a + 1), x1), y1), COLORS[kind], -1)
    for h in range(0, 25, 3):
        x = x0 + int(h * 3600 * px)
        cv2.line(img, (x, y1), (x, y1 + 6), MUTED, 1)
        _text(img, f"{h:02d}", (x - 9, y1 + 24), 0.45, MUTED)
    lx = x0
    for kind, color in COLORS.items():
        cv2.rectangle(img, (lx, 262), (lx + 14, 276), color, -1)
        _text(img, kind, (lx + 20, 275), 0.5, TEXT)
        lx += 150

    # Category totals
    _text(img, "Time by category", (40, 325), 0.7, TEXT, 2)
    biggest = max(s["totals"].values()) or 1
    for i, kind in enumerate(COLORS):
        y = 350 + i * 38
        _text(img, kind, (40, y + 20), 0.55, TEXT)
        w = int(300 * s["totals"][kind] / biggest)
        cv2.rectangle(img, (150, y + 4), (150 + max(w, 2), y + 26), COLORS[kind], -1)
        _text(img, fmt_dur(s["totals"][kind]), (160 + w, y + 21), 0.5, MUTED)

    # Top apps
    _text(img, "Top apps (active time)", (560, 325), 0.7, TEXT, 2)
    top = s["apps"].most_common(8)
    most = top[0][1] if top else 1
    for i, (app, secs) in enumerate(top):
        y = 350 + i * 30
        _text(img, app[:30], (560, y + 18), 0.5, TEXT)
        w = int(200 * secs / most)
        cv2.rectangle(img, (820, y + 5), (820 + max(w, 2), y + 22), (200, 140, 60), -1)
        _text(img, fmt_dur(secs), (828 + w, y + 19), 0.45, MUTED)

    # Last 7 days trend
    _text(img, "Last 7 days", (40, 640), 0.7, TEXT, 2)
    end = datetime.date.fromisoformat(day)
    lookback = (datetime.date.today() - end).days + 8
    pcts = daily_percentages(data_dir / "activity.db", cfg["sample_interval_sec"], cfg["neutral_weight"], lookback)
    base_y, max_h, bar_w, step = 830, 140, 100, 145
    goal_y = base_y - int(max_h * goal / 100)
    cv2.line(img, (40, goal_y), (W - 40, goal_y), MUTED, 1, cv2.LINE_AA)
    _text(img, f"goal {goal}%", (W - 125, goal_y - 6), 0.45, MUTED)
    cv2.line(img, (40, base_y), (W - 40, base_y), (70, 70, 70), 1)
    for i in range(7):
        d = end - datetime.timedelta(days=6 - i)
        p = pcts.get(d.isoformat())
        x = 70 + i * step
        if p is not None:
            color = COLORS["productive"] if p >= goal else COLORS["idle"] if p >= goal - 20 else COLORS["distracting"]
            top_y = base_y - max(2, int(max_h * p / 100))
            cv2.rectangle(img, (x, top_y), (x + bar_w, base_y), color, -1)
            _text(img, f"{p:.0f}%", (x + 30, top_y - 8), 0.55, TEXT)
        else:
            _text(img, "no data", (x + 18, base_y - 10), 0.45, MUTED)
        _text(img, d.strftime("%a %d"), (x + 22, base_y + 22), 0.5, TEXT if d == end else MUTED)

    for i, line in enumerate(message_for(pct, goal, random.Random(day)).split("\n")):
        _text(img, line, (40, H - 60 + i * 28), 0.65, (120, 220, 255), 1)

    out_dir = data_dir / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{day}.png"
    cv2.imwrite(str(out), img)
    return out
