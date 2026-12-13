"""Turns raw samples into daily totals, productivity % and goal streaks."""
import datetime
import sqlite3
from collections import Counter

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"}
KINDS = ("productive", "neutral", "distracting", "idle", "away", "off")

MESSAGES = {
    "great": [
        "Great focus today! Keep this streak alive.",
        "You're in the zone. Protect this momentum.",
    ],
    "ok": [
        "Decent day, but you can push yourself more. One more focused hour?",
        "You're close to your goal. Close one distracting tab and go.",
    ],
    "low": [
        "Today slipped a bit. Start a 25-minute focus sprint right now.",
        "Distractions are winning today. Put the phone away and pick one task.",
    ],
    "daily": [
        "Why daily? 1% better every day is ~37x better in a year.",
        "Consistency beats intensity. Show up again tomorrow.",
        "Small focused days compound into big results.",
    ],
}


def fmt_dur(seconds):
    m = int(seconds // 60)
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def app_label(process, title):
    name = process[:-4] if process.lower().endswith(".exe") else process
    if process.lower() in BROWSERS:
        parts = [p.strip() for p in title.split(" - ") if p.strip()]
        if len(parts) >= 2:
            return f"{name}: {parts[-2][:28]}"
    return name


def load_day(db_path, day):
    try:
        conn = sqlite3.connect(db_path)
        try:
            return conn.execute(
                "SELECT ts, process, title, category, state FROM samples WHERE day=? ORDER BY ts", (day,)
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []


def percent(totals, neutral_weight):
    active = totals["productive"] + totals["neutral"] + totals["distracting"]
    if not active:
        return 0.0
    return 100.0 * (totals["productive"] + neutral_weight * totals["neutral"]) / active


def summarize(rows, interval, neutral_weight):
    totals = dict.fromkeys(KINDS, 0.0)
    apps = Counter()
    timeline = []  # (start_ts, duration, kind)
    for i, (ts, process, title, category, state) in enumerate(rows):
        gap = rows[i + 1][0] - ts if i + 1 < len(rows) else interval
        dur = min(gap, interval * 3)
        kind = category if state == "active" else state
        totals[kind] += dur
        timeline.append((ts, dur, kind))
        if state == "active":
            apps[app_label(process, title)] += dur
        if gap > dur:  # tracker wasn't running: laptop off, asleep or app closed
            totals["off"] += gap - dur
            timeline.append((ts + dur, gap - dur, "off"))
    return {
        "totals": totals,
        "active": totals["productive"] + totals["neutral"] + totals["distracting"],
        "percent": percent(totals, neutral_weight),
        "apps": apps,
        "timeline": timeline,
    }


def daily_percentages(db_path, interval, neutral_weight, days=60):
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    result = {}
    try:
        conn = sqlite3.connect(db_path)
        try:
            rows = conn.execute(
                "SELECT day, category, COUNT(*) FROM samples WHERE day>=? AND state='active' "
                "GROUP BY day, category", (since,)
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return result
    per_day = {}
    for day, category, count in rows:
        per_day.setdefault(day, dict.fromkeys(KINDS, 0.0))[category] += count * interval
    for day, totals in per_day.items():
        result[day] = percent(totals, neutral_weight)
    return result


def goal_streak(day_percents, goal):
    """Consecutive days meeting the goal, ending today (or yesterday if today isn't there yet)."""
    day = datetime.date.today()
    if day_percents.get(day.isoformat(), 0) < goal:
        day -= datetime.timedelta(days=1)
    streak = 0
    while day_percents.get(day.isoformat(), -1) >= goal:
        streak += 1
        day -= datetime.timedelta(days=1)
    return streak


def load_since(db_path, day, after_ts):
    """Only the samples newer than `after_ts`, so the widget doesn't re-read the whole day."""
    try:
        conn = sqlite3.connect(db_path)
        try:
            return conn.execute(
                "SELECT ts, process, title, category, state FROM samples WHERE day=? AND ts>? ORDER BY ts",
                (day, after_ts),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []


def _run(db_path, sql, params=(), fetch=False):
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            "CREATE TABLE IF NOT EXISTS goals (day TEXT PRIMARY KEY, text TEXT, hours REAL);"
            "CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY, day TEXT, text TEXT, done INTEGER DEFAULT 0);"
            "CREATE TABLE IF NOT EXISTS focus_sessions (day TEXT, start REAL, minutes REAL);"
        )
        cur = conn.execute(sql, params)
        rows = cur.fetchall() if fetch else None
        conn.commit()
        return rows
    finally:
        conn.close()


def get_goal(db_path, day):
    """Return (text, hours) for the day, or None if you haven't checked in yet."""
    rows = _run(db_path, "SELECT text, hours FROM goals WHERE day=?", (day,), fetch=True)
    return rows[0] if rows else None


def set_goal(db_path, day, text, hours):
    _run(db_path, "INSERT OR REPLACE INTO goals VALUES (?,?,?)", (day, text, hours))


def open_tasks(db_path, day):
    """Today's tasks plus anything unfinished from earlier days."""
    return _run(db_path, "SELECT id, text, done FROM tasks WHERE done=0 OR day=? ORDER BY done, id",
                (day,), fetch=True)


def add_task(db_path, day, text):
    _run(db_path, "INSERT INTO tasks (day, text) VALUES (?,?)", (day, text))


def set_task_done(db_path, task_id, done):
    _run(db_path, "UPDATE tasks SET done=?, day=? WHERE id=?",
         (int(done), datetime.date.today().isoformat(), task_id))


def add_focus_session(db_path, start, minutes):
    day = datetime.date.fromtimestamp(start).isoformat()
    _run(db_path, "INSERT INTO focus_sessions VALUES (?,?,?)", (day, start, minutes))


def count_focus_sessions(db_path, day):
    return _run(db_path, "SELECT COUNT(*) FROM focus_sessions WHERE day=?", (day,), fetch=True)[0][0]


def message_for(pct, goal, rng):
    tier = "great" if pct >= goal else "ok" if pct >= goal - 20 else "low"
    return f"{rng.choice(MESSAGES[tier])}\n{rng.choice(MESSAGES['daily'])}"
