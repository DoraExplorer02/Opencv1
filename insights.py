"""Personal productivity ideas based on today's data, plus general tips."""
import datetime
import math
from collections import Counter

from stats import app_label, fmt_dur

TIPS = [
    "Start with your hardest task first, while your energy is highest.",
    "Put your phone in another room during a focus session.",
    "Write tomorrow's top 3 tasks tonight so you can start instantly.",
    "Close every tab you don't need for the current task.",
    "If a task takes under 2 minutes, do it now. Otherwise add it to your list.",
    "Stuck? Work on it for just 5 minutes. Starting is the hardest part.",
    "Turn on Do Not Disturb during focus sessions (Links > Windows Do Not Disturb).",
    "Every 20 minutes, look at something 20 feet away for 20 seconds to rest your eyes.",
    "Drink water and stretch during breaks. Avoid scrolling your phone.",
    "Break a big goal into tasks you can finish in under an hour.",
    "Teach what you studied out loud in 2 minutes. It shows what you really know.",
    "Same time, same place, every day: routine makes focus automatic.",
]


def insights(rows, summary, goal_hours, sessions, interval):
    out = []
    by_hour, distractions = Counter(), Counter()
    for ts, process, title, category, state in rows:
        if state != "active":
            continue
        if category == "productive":
            by_hour[datetime.datetime.fromtimestamp(ts).hour] += interval
        elif category == "distracting":
            distractions[app_label(process, title)] += interval

    focused = summary["totals"]["productive"]
    remaining = goal_hours * 3600 - focused
    if remaining > 0:
        out.append(f"{fmt_dur(remaining)} more focus to hit today's {goal_hours:g}h goal, "
                   f"about {math.ceil(remaining / 1500)} focus session(s).")
    else:
        out.append("You hit today's focus goal! Anything extra is a bonus.")
    if by_hour:
        hour, secs = by_hour.most_common(1)[0]
        out.append(f"Your most focused hour today: {hour:02d}:00-{hour + 1:02d}:00 ({fmt_dur(secs)}). "
                   "Do your hardest work at this time.")
    if distractions:
        app, secs = distractions.most_common(1)[0]
        out.append(f"Biggest distraction: {app} ({fmt_dur(secs)}). Close it before your next session.")
    if sessions:
        out.append(f"{sessions} focus session(s) completed today. Nice work.")
    else:
        out.append("No focus sessions yet. Press Ctrl+Alt+F to start one.")
    return out
