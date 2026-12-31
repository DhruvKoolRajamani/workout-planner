"""Adjust the coming days for what actually happened. It only ever removes load."""
from datetime import timedelta
from statistics import mean

from . import library as lib

# Training load per hour by session RPE (1-10): the usual RPE-to-TSS approximation.
LOAD_PER_HOUR = {1: 20, 2: 30, 3: 40, 4: 50, 5: 60, 6: 70, 7: 80, 8: 100, 9: 120, 10: 140}
# Share of the effort that lands on running tissues (impact, braking, lunging).
LEG_IMPACT = {"squash": 1.0, "tennis": 0.9, "badminton": 0.9, "basketball": 1.0, "soccer": 1.0, "football": 1.0,
              "run": 1.0, "hike": 0.7, "climbing": 0.4, "ski": 0.8, "strength": 0.7, "ride": 0.4, "yoga": 0.1,
              "rowing": 0.4, "swim": 0.1}


def impromptu_load(minutes, rpe):
    if rpe not in LOAD_PER_HOUR:
        raise ValueError("RPE must be a whole number from 1 to 10")
    if not 0 < minutes <= 600:
        raise ValueError("minutes must be between 1 and 600")
    return round(minutes / 60 * LOAD_PER_HOUR[rpe])


def _monday(d):
    return d - timedelta(d.weekday())


def _ease(s, speed, reason, notes):
    """Replace a demanding session with an easier one of the same slot."""
    w = s.workout
    if w.kind == "long_run":
        new = lib.long_run(speed, max(5, round(w.km / 1.609 * 0.75)))
    elif w.sport == "WeightTraining":
        new = lib.mobility(focus="upper" if w.kind == "gym_push" else "lower")
    elif w.sport == "Ride":
        new = lib.ride(w.minutes * 0.7)
    else:
        new = lib.easy_run(speed, min(40, w.minutes))
    if new.load < w.load or w.sport == "WeightTraining":
        notes.append(f"{s.day} {w.name} -> {new.name}: {reason}")
        s.workout = new


def cap_growth(sessions, history, runs, today, cfg, speed, first_week):
    """Keep this week and next within a safe step up from the last four weeks.

    history / runs: {monday: load} for all sport and for running. The current week counts as
    what is done so far plus what is still planned, so `next` works before the week is over.
    """
    notes, g = [], cfg.guardrails
    this = _monday(today)
    for monday in (this, this + timedelta(7)):
        week = [s for s in sessions if _monday(s.day) == monday]
        if monday <= first_week or not week:
            continue
        for label, loads, group, step, floor in (
                ("running", runs, [s for s in week if s.workout.sport == "Run"], g.max_run_step, 70),
                ("total", history, week, g.max_total_step, 130)):
            ref = [loads.get(monday - timedelta(7 * n), 0) for n in range(1, 5)]
            cap = max(floor, sum(ref) / 4 * step)
            planned = sum(s.workout.load for s in group)
            if planned > cap * 1.03:
                for s in group:
                    s.workout = lib.scaled(s.workout, speed, cap / planned)
                notes.append(f"week of {monday}: {label} load cut from {planned} to about {cap:.0f}, "
                             f"because the last 4 weeks averaged {sum(ref) / 4:.0f}")
    return notes


def apply_sickness(sessions, sick, today, speed, light_gym):
    """Rest while ill, then a ramp back that lasts at least as long as the illness (2-10 days)."""
    notes = []
    for x in sick:
        start = x.start
        end = x.end or max(today + timedelta(1), start)
        days = (end - start).days + 1
        ramp = min(10, max(2, days)) + (3 if x.fever else 0)
        for s in sessions:
            k, w = (s.day - end).days, s.workout
            if s.day < max(today, start) or k > ramp or w.sport == "Rest":
                continue
            if k <= 0:
                s.workout = lib.rest_day()
            elif w.sport == "WeightTraining":
                s.workout = lib.mobility() if k <= ramp / 2 else light_gym(s)
            elif w.sport in ("Run", "Ride"):
                f = 0.5 if k <= ramp / 2 else 0.7
                minutes = min(30 if k <= 2 else 60, w.minutes * f)
                s.workout = lib.ride(minutes) if w.sport == "Ride" else lib.easy_run(speed, minutes)
            if s.workout.name != w.name:
                notes.append(f"{s.day} {w.name} -> {s.workout.name}: {'ill' if k <= 0 else 'returning from illness'}")
    return notes


def spacing(sessions, today, actual, speed):
    """Make room around hard runs the athlete picked."""
    notes = []
    picked = [s for s in sessions if s.chosen and s.workout.hard and s.workout.sport == "Run"
              and (s.day >= today or actual.get(s.day, 0) > 0)]
    for p in picked:
        for s in sessions:
            if s.chosen or s.day < today or s.workout.sport != "Run" or not s.workout.hard:
                continue
            gap = 3 if s.workout.kind == p.workout.kind == "long_run" else 1
            if abs((s.day - p.day).days) <= gap:
                new = lib.easy_run(speed, min(45, s.workout.minutes))
                notes.append(f"{s.day} {s.workout.name} -> {new.name}: too close to your {p.workout.name} on {p.day}")
                s.workout = new
    return notes


def adapt(sessions, baseline, today, actual, impromptu, wellness, cfg, speed):
    """sessions are mutated and returned with a list of explanations.

    baseline: {monday: planned load before any adaptation}
    actual: {date: recorded load} from Intervals.icu
    impromptu: ExtraSport entries logged by the athlete
    """
    notes, g = [], cfg.guardrails
    horizon = today + timedelta(cfg.plan.swap_window_days)
    upcoming = lambda: [s for s in sorted(sessions, key=lambda s: s.day) if today <= s.day <= horizon]

    # 1. Tissue protection: a demanding extra session eases key work that day and the next.
    for x in impromptu:
        d = x.date
        impact = LEG_IMPACT.get(x.sport.lower(), 0.8)
        if d < today - timedelta(1) or x.load * impact < 40:
            continue
        for s in upcoming():
            if d <= s.day <= d + timedelta(1) and (s.workout.hard or s.workout.leg_stress):
                _ease(s, speed, f"{x.sport} {x.minutes} min at RPE {x.rpe}", notes)

    # A day that came in far above plan has the same effect, whatever the sport was.
    eve = today - timedelta(1)
    planned = sum(s.workout.load for s in sessions if s.day == eve)
    if actual.get(eve, 0) >= planned + 50:
        for s in upcoming():
            if s.day == today and s.workout.hard:
                _ease(s, speed, f"yesterday's recorded load was {actual[eve]:.0f} against {planned} planned", notes)

    # 2. Weekly budget: trim when the projected week exceeds the planned load.
    monday, sunday = _monday(today), _monday(today) + timedelta(6)
    if monday in baseline:
        extra = {}
        for x in impromptu:
            if not x.tracked:
                extra[x.date] = extra.get(x.date, 0) + x.load
        projected = 0
        for i in range(7):
            d = monday + timedelta(i)
            planned = sum(s.workout.load for s in sessions if s.day == d)
            done = actual.get(d, 0)
            projected += (done if d < today else max(done, planned) if d == today else planned) + extra.get(d, 0)
        excess = projected - baseline[monday] * g.load_tolerance
        order = {"endurance_ride": 0, "tempo_ride": 0, "easy_run": 1, "recovery_run": 1}
        cands = [s for s in sessions if today <= s.day <= sunday and s.workout.kind in order and not s.chosen
                 and not (s.day == today and actual.get(today, 0) > 0)]
        for s in sorted(cands, key=lambda s: (order[s.workout.kind], s.day)):
            if excess <= 3:
                break
            old = s.workout
            keep = max(0.0, 1 - excess / old.load)
            if keep < 0.5:
                new = lib.rest_day()
            else:
                new = lib.ride(old.minutes * keep) if old.sport == "Ride" else lib.easy_run(speed, old.minutes * keep)
            if new.load >= old.load:
                continue
            notes.append(f"{s.day} {old.name} -> {new.name}: week projected {round(excess)} load over plan")
            excess -= old.load - new.load
            s.workout = new
        if excess > 3:
            notes.append(f"this week is still about {excess:.0f} load over plan; keep the rest easy")

    # 3. Readiness: fatigue or recovery markers ease the next key session within two days.
    reason = readiness(wellness, today, g)
    if reason:
        for s in upcoming():
            if s.day <= today + timedelta(1) and s.workout.hard:
                _ease(s, speed, reason, notes)
    return sessions, notes


def readiness(wellness, today, g):
    rows = {r.id: r for r in wellness}
    # Form going into today is yesterday's; today's row already counts planned workouts.
    now = rows.get(today - timedelta(1))
    if now and now.ctl is not None and now.ctl - now.atl < g.form_floor:
        return f"form {now.ctl - now.atl:.0f} is below {g.form_floor}"
    for field in ("hrv", "hrvSDNN", "restingHR"):
        get = lambda a, b: [x for n in range(a, b) if (x := getattr(rows.get(today - timedelta(n)), field, None))]
        recent, base = get(0, 3), get(3, 31)
        if len(recent) < 2 or len(base) < 10:
            continue               # missing data is not a signal
        if field == "restingHR" and mean(recent) > mean(base) + g.rhr_rise:
            return f"resting HR {mean(recent):.0f} vs usual {mean(base):.0f}"
        if field != "restingHR" and mean(recent) < mean(base) * g.hrv_drop:
            return f"HRV {mean(recent):.0f} vs usual {mean(base):.0f}"
    return None
