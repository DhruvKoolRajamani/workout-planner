"""Full rest days: when one is due, and what happens to the sessions planned for it.

Three kinds of evidence count: accrued fatigue (form, as a share of fitness), how it felt (your check-in, effort scores) and
recovery (HRV and resting heart rate, from Intervals.icu or Apple Health). Two points make a full rest day.
"""
from datetime import timedelta
from math import exp
from statistics import mean

from . import planner
from .adapt import LOAD_PER_HOUR
from .models import GymLoad, RestDay, Signal

RUN_DOWN, RECOVERED = 34, 67                    # recovery scores: red below the first, green from the second
FEEL = {"fresh": -1, "normal": 0, "tired": 1, "exhausted": 2}


def _monday(d):
    return d - timedelta(d.weekday())


# ---------- gym effort ----------

KINDS = ("push", "pull", "legs")
USUAL = 60                                      # 45 minutes at effort 7, until there are ratings


def effort_load(minutes, rpe):
    low = min(9, int(rpe))
    return minutes / 60 * (LOAD_PER_HOUR[low] + (rpe - low) * (LOAD_PER_HOUR[low + 1] - LOAD_PER_HOUR[low]))


def gym_loads(activities, lifts):
    """Heart rate says little about lifting, so each session counts for what Intervals.icu made of it or for its effort times its minutes,
    whichever is more. Without an overall rating the average of the logged exercises stands in, and without those, your other sessions."""
    found, felt = [], {}
    for x in lifts:
        if x.rpe:
            felt.setdefault(x.date, []).append(x.rpe)
    gym = [(a.start_date_local[:10], a) for a in activities if a.type == "WeightTraining"]
    for day, a in gym:
        rpe = a.icu_rpe or next((mean(v) for d, v in felt.items() if str(d) == day), None)
        recorded = a.icu_training_load or 0
        found.append(GymLoad(day=day, id=str(a.id), kind=next((k for k in KINDS if k in (a.name or "").lower()), None), recorded=recorded,
                             load=round(max(recorded, effort_load((a.moving_time or 0) / 60, rpe) if rpe else 0)), rated=bool(rpe)))
    seen = {g.day for g in found}
    for day in {x.date for x in lifts} - seen:       # logged, but the watch stayed off
        found.append(GymLoad(day=day, id=None, kind=None, recorded=0, load=round(effort_load(45, mean(felt[day]))) if day in felt else 0, rated=day in felt))
    found = [g if g.rated else g.model_copy(update={"load": max(g.recorded, usual_gym(found, g.kind))}) for g in found]
    return sorted(found, key=lambda g: g.day)


def usual_gym(done, kind=None):
    """What a session like this costs, from your last rated ones."""
    rated = [g for g in done if g.rated]
    some = [g.load for g in rated if g.kind == kind][-6:] or [g.load for g in rated][-6:]
    return round(mean(some)) if some else USUAL


def unseen(gym, impromptu):
    """{day: load Intervals.icu does not know about}"""
    out = {}
    for day, load in [(g.day, g.load - g.recorded) for g in gym] + [(x.date, x.load) for x in impromptu if not x.tracked]:
        out[day] = out.get(day, 0) + load
    return out


def steady(gym, per_week):
    """The daily share of it before the first session we know of: you are taken to have trained as often then. Otherwise the first weeks
    of ratings would all look like fatigue and none of it like fitness."""
    return mean(g.load - g.recorded for g in gym) * per_week / 7 if gym else 0


# ---------- form ----------

def step(x, load):
    return tuple(v + (load - v) * (1 - exp(-1 / days)) for v, days in zip(x, (42, 7)))


def fitness(wellness, day, done=None, more=None, start=0):
    """(fitness, fatigue) going into `day`. done: what was recorded the day before, if Intervals.icu still mixes it with plans.
    more: load it does not know about; start: how much of that there was each day before the first of it."""
    now = next((r for r in wellness if r.id == day - timedelta(1 if done is None else 2)), None)
    if not now or now.ctl is None or now.atl is None:
        return None
    known = (now.ctl, now.atl)
    if done is not None:
        known = step(known, done)
    extra, more = (start, start), {d: v for d, v in (more or {}).items() if d < day}
    if more:
        first = min(more)
        for n in range((day - first).days):
            extra = step(extra, more.get(first + timedelta(n), 0))
    return tuple(a + b for a, b in zip(known, extra))


def percent(x):
    return 100 * (x[0] - x[1]) / max(x[0], 25)               # a beginner's first weeks are not an alarm


def felt(how, morning=None, trained=False, evening=False, when=""):
    """(the sign in a check-in or None, what the evening says next to the morning).

    The evening replaces the morning, and the change between them is judged by the day: a step down to tired is what training does, the
    same without training is not, and two steps down without training count once more."""
    if not how:
        return None, ""
    order = list(FEEL)
    points, text, about = FEEL[how], f"you {'felt' if evening else 'feel'} {how}{when}", ""
    if evening and morning:
        worse = order.index(how) - order.index(morning)
        if worse > 0 and trained and worse == 1 and how == "tired":
            return None, "A little more tired than this morning, which is normal after training."
        if worse > 0:
            about = f"Worse than this morning{'' if trained else ', without training'}."
            text += f", after a {morning} morning"
            points += worse >= 2 and not trained and how == "tired"
        elif worse < 0:
            about = "Better than this morning, so this morning no longer counts."
    return Signal(points=points, text=text, alone=how == "tired") if points else None, about


def signals(wellness, today, g, feel=None, efforts=(), done=None, more=None, start=0, ready=None):
    """done: today's recorded load once today's training is over; the question is then about tomorrow. feel: the sign from felt(). ready: today's recovery score."""
    out = []
    now = fitness(wellness, today + timedelta(0 if done is None else 1), done, more, start)
    f = percent(now) if now else 0
    if f <= g.form_tired:
        out.append(Signal(points=2 if f <= g.form_rest else 1, text=f"form is {f:.0f}% of fitness"))
    if feel:
        out.append(feel)
    if efforts and max(efforts) >= 8:
        out.append(Signal(points=1, text=f"effort {max(efforts):.0f}/10 in the last two days"))
    rows = {r.id: r for r in wellness}
    for field, name in (("hrv", "HRV"), ("hrvSDNN", "HRV"), ("restingHR", "resting HR")):
        get = lambda a, b: [x for n in range(a, b) if (x := getattr(rows.get(today - timedelta(n)), field, None))]
        recent, base = get(0, 3), get(3, 31)
        if len(recent) < 2 or len(base) < 10 or any(s.text.startswith(name) for s in out):
            continue               # missing data is not a signal
        if (mean(recent) > mean(base) + g.rhr_rise) if field == "restingHR" else (mean(recent) < mean(base) * g.hrv_drop):
            out.append(Signal(points=1, text=f"{name} {mean(recent):.0f} vs usual {mean(base):.0f}", alone=True))
    if ready is not None and ready < RUN_DOWN and not any(s.text.startswith(("HRV", "resting HR")) for s in out):      # else it counts twice
        out.append(Signal(points=1, text=f"recovery {ready}%", alone=True))
    return out


def score(found):
    return sum(s.points for s in found)


def why(found):
    return ", ".join(s.text for s in found if s.points > 0)


def clear(sessions, day, reason, rest_weekday, until, races=(), trips=()):
    """Empty a day. What fits on the week's planned rest day trades places with it, the rest is left out."""
    here = sorted((s for s in sessions if s.day == day and s.workout.sport != "Rest"), key=lambda s: not s.workout.hard)
    free = _monday(day) + timedelta(rest_weekday)
    usable = day < free <= until and not any(s.day == free for s in sessions) and not any(0 <= (r - free).days <= 3 for r in races)
    usable = usable and not any(t.start <= free <= t.end for t in trips)
    moved, dropped, before = {}, [], set(planner.check(sessions))
    for s in here:
        s.day = free
        if usable and set(planner.check(sessions)) <= before:
            moved[s.key] = free
        else:
            s.day = day
            dropped.append(s.key)
    names = lambda keys: ", ".join(s.workout.name for s in here if s.key in keys)
    about = [f"Moved to {free:%A}: {names(moved)}."] if moved else []
    about += [f"Left out: {names(dropped)}."] if dropped else []
    return RestDay(why=reason, moved=moved, dropped=dropped, about=" ".join(about))


def apply(sessions, rests):
    """The sessions with every rest day in place."""
    moved = {k: d for r in rests.values() if not r.off for k, d in r.moved.items()}
    dropped = {k for r in rests.values() if not r.off for k in r.dropped}
    for s in sessions:
        s.day = moved.get(s.key, s.day)
    return [s for s in sessions if s.key not in dropped]


def release(rests, key):
    """The athlete now decides about this session."""
    for day, r in rests.items():
        rests[day] = r.model_copy(update={"moved": {k: d for k, d in r.moved.items() if k != key}, "dropped": [k for k in r.dropped if k != key]})
