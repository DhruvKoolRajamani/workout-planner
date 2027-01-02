"""How running and cycling develop over months: threshold, heart rate at an easy effort, and what that means for the next goal race.

Nothing here draws, stores or calls anybody."""
from datetime import date, timedelta
from statistics import mean

from .models import EasyPoint, Point, Progress, RaceOutlook, SportProgress, Steady

MILE = 1609.344
SPORTS = {"Run": ("Run", "TrailRun", "VirtualRun"), "Ride": ("Ride", "VirtualRide", "GravelRide")}
# Of threshold: the range that counts as easy, and the one effort every session is converted to, so a slower day does not look like a fitter one.
EASY = {"Run": (0.65, 0.88, 0.80), "Ride": (0.55, 0.75, 0.65)}
WARM_UP, FEWEST_MINUTES, LONG = 10, 12, 40      # minutes
SHOWN = 183                                     # days of easy sessions in the chart
WINDOW, STEP = 90, 14                           # a threshold is the best evidence of 90 days, looked at every two weeks
ENOUGH, SPREAD = 6, 21                          # sessions, and days between the first and the last, before there is a trend
HOLD = {10000: (97, 101), 21097: (92, 96), 42195: (81, 89)}     # % of threshold a recreational runner holds for the distance


# ---------- one session ----------

def steady(streams, sport, threshold, hills=1.0):
    """What an activity says about easy effort, or None if it cannot tell. hills: grade adjusted speed over speed."""
    low, high, _ = EASY[sport]
    clock, heart, work = (streams.get(k) or [] for k in ("time", "heartrate", "velocity_smooth" if sport == "Run" else "watts"))
    minutes = {}
    for t, h, x in zip(clock, heart, work):
        if t >= 60 * WARM_UP and h and x is not None:
            minutes.setdefault(t // 60, []).append((h, x * hills))
    rows = [(mean(h for h, _ in m), mean(x for _, x in m)) for m in minutes.values() if len(m) >= 10]
    rows = [(h, x) for h, x in rows if low <= x / threshold <= high]
    if len(rows) < FEWEST_MINUTES:
        return None
    half = len(rows) // 2
    per_beat = lambda part: mean(x for _, x in part) / mean(h for h, _ in part)
    return {"minutes": len(rows), "hr": round(mean(h for h, _ in rows), 1), "work": round(mean(x for _, x in rows), 3),
            "drift": round(100 * (per_beat(rows[:half]) / per_beat(rows[half:]) - 1), 1) if len(rows) >= LONG else None}


def at_reference(s, reference):
    """Heart rate the session would have had at the reference effort: above resting, it rises in step with the effort."""
    return s.rest + (s.hr - s.rest) * reference / s.work


def slope(points):
    """(beats per 30 days, [start, end] of the line, is it more than chance?) or None while there are too few."""
    if len(points) < ENOUGH or (points[-1].day - points[0].day).days < SPREAD:
        return None
    x = [(p.day - points[0].day).days for p in points]
    y = [p.hr for p in points]
    mx, my = mean(x), mean(y)
    wide = sum((a - mx) ** 2 for a in x)
    b = sum((a - mx) * (c - my) for a, c in zip(x, y)) / wide
    off = sum((c - my - b * (a - mx)) ** 2 for a, c in zip(x, y)) / (len(x) - 2)
    return b * 30, [my - b * mx, my + b * (x[-1] - mx)], abs(b) > 2.5 * (off / wide) ** 0.5     # 2.5 errors: these are small samples


# ---------- one sport ----------

def threshold_windows(today):
    """The 90 days before every second week of the last year, oldest first."""
    ends = [today - timedelta(STEP * n) for n in range(26, -1, -1)]
    return [(e - timedelta(WINDOW), e) for e in ends]


def threshold_points(curves):
    """[(day, m/s)] from Intervals.icu's critical speed of each window. Poor fits are left out."""
    out = []
    for c in curves:
        m = next((m for m in c.paceModels or [] if m.type == "CS"), None)
        if m and m.criticalSpeed and 1.2 < m.criticalSpeed < 7 and (m.r2 or 0) >= 0.98:
            out.append(Point(day=date.fromisoformat(c.end_date_local[:10]), value=m.criticalSpeed))
    return out


def eftp_points(wellness, sport="Ride"):
    """[(day, W)], one a week: Intervals.icu keeps its estimate for every day."""
    days = {r.id: v for r in wellness if (v := next((s.eftp for s in r.sportInfo or [] if s.type == sport and s.eftp), None))}
    last = max(days, default=None)
    return [Point(day=d, value=days[d]) for d in sorted(days) if (last - d).days % 7 == 0]


def sport_progress(sport, today, history, setting, sessions, goal=None):
    """None when there is nothing to show at all. goal: the threshold the target race needs."""
    mine = sorted((s for s in sessions if s.sport == sport and s.minutes and s.day > today - timedelta(SHOWN)), key=lambda s: s.day)
    if not history and not mine:
        return None
    now = history[-1].value if history else None
    before = next((p.value for p in reversed(history) if (history[-1].day - p.day).days >= WINDOW - 7), None)
    change = 100 * (now / before - 1) if now and before else None
    state, word = ("idle", "No estimate yet") if not now else ("idle", "No comparison yet") if change is None else (
        ("good", "Improving") if change >= 1 else ("warn", "Lower") if change <= -2 else ("idle", "Steady"))
    values = [p.value for p in history]
    threshold = setting or now
    reference = threshold * EASY[sport][2] if threshold else None
    points = [EasyPoint(day=s.day, hr=round(at_reference(s, reference), 1), raw=s.hr, work=s.work, minutes=s.minutes) for s in mine] if reference else []
    line = slope(points)
    if line and abs(line[0]) >= 1 and not line[2]:
        line, easy_state, easy_word = None, "idle", "No clear trend yet: sessions differ too much"
    elif line:
        easy_state, easy_word = (("good", "Falling: getting fitter") if line[0] <= -1 else ("warn", "Rising") if line[0] >= 1 else ("idle", "Steady"))
    else:
        days = (points[-1].day - points[0].day).days if points else 0
        easy_state, easy_word = "idle", f"Trend after {ENOUGH} sessions over 3 weeks ({len(points)} over {days} days so far)"
    last_long = next((s for s in reversed(mine) if s.drift is not None), None)
    return SportProgress(now=now, before=before, change=change, state=state, word=word, low=min(values, default=None), best=max(values, default=None),
                         setting=setting, goal=goal, history=history, reference=reference, easy=points, easy_now=mean(p.hr for p in points[-3:]) if points else None,
                         easy_slope=line and line[0], easy_line=line[1] if line else [], easy_state=easy_state, easy_word=easy_word,
                         drift=last_long and last_long.drift, drift_day=last_long and last_long.day)


# ---------- the race ----------

def outlook(races, threshold, today):
    """The next race with a target time and a distance we can judge, else the next one without a target."""
    near = lambda r: next((k for k in HOLD if abs(r.metres - k) <= 0.03 * k), None)
    able = [r for r in races if r.sport == "Run" and near(r)]
    race = next((r for r in able if r.seconds), able[0] if able else None)
    if not race or not threshold:
        return None
    low, high = HOLD[near(race)]
    time = lambda percent: race.metres / (threshold * percent / 100)
    middle = (low + high) / 2
    need = race.metres / race.seconds / (middle / 100) if race.seconds else None
    if not race.seconds:
        state, word = "idle", "No target time set"
    elif time(high) > race.seconds:
        state, word = "warn", "Not there yet"
    elif time(middle) > race.seconds:
        state, word = "info", "Within reach"
    else:
        state, word = "good", "On course"
    return RaceOutlook(name=race.name, day=race.day, days=(race.day - today).days, target=race.seconds, likely=round(time(middle)),
                       best=round(time(high)), worst=round(time(low)), need=need, state=state, word=word)


def build(today, curves, year, settings, sessions, races):
    """settings: {sport: threshold set in Intervals.icu}."""
    pace = threshold_points(curves)
    race = outlook(races, pace[-1].value if pace else settings.get("Run"), today)
    return Progress(run=sport_progress("Run", today, pace, settings.get("Run"), sessions, race and race.need),
                    ride=sport_progress("Ride", today, eftp_points(year), settings.get("Ride"), sessions), race=race)
