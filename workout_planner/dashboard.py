"""What the Today page shows: three scores, the trends behind them and the thresholds that colour them. Nothing here draws or stores."""
from datetime import timedelta
from statistics import mean, stdev

from . import recovery
from .models import Dashboard, DashDay, DashWeek, Dial, HealthDay, Ring, Vital

NEED = 480                                      # minutes of sleep that count as enough
BASE, FEWEST = 30, 7                            # days a baseline looks back, and how many of them must have a value
WEIGHTS = {"HRV": 0.5, "resting HR": 0.3, "sleep": 0.2}
EASY_ZONES = 2


def _clamp(x, low, high):
    return max(low, min(high, x))


# ---------- recovery ----------

def baseline(values, day):
    """(mean, spread) of the 30 days before `day`, or None while there are too few."""
    past = [v for n in range(1, BASE + 1) if (v := values.get(day - timedelta(n))) is not None]
    return (mean(past), stdev(past)) if len(past) >= FEWEST else None


def part(value, base, floor, better):
    """0 to 100 for one reading. An ordinary day is 60, each standard deviation is worth 25. floor: the least spread to assume,
    so a very steady person is not scored on noise."""
    return _clamp(60 + 25 * better * (value - base[0]) / max(base[1], floor), 0, 100)


def recovery_score(day, hrv, rhr, sleep):
    """(score or None, the parts it is made of). A part without data leaves its weight to the others; sleep alone is not a score."""
    parts = {}
    if hrv.get(day) is not None and (b := baseline(hrv, day)):
        parts["HRV"] = part(hrv[day], b, 0.05 * b[0], 1)
    if rhr.get(day) is not None and (b := baseline(rhr, day)):
        parts["resting HR"] = part(rhr[day], b, 2, -1)
    if not parts:
        return None, []
    if sleep.get(day):
        parts["sleep"] = min(100, 100 * sleep[day] / NEED)
    total = sum(WEIGHTS[k] for k in parts)
    return round(sum(WEIGHTS[k] * v for k, v in parts.items()) / total), list(parts)


def recovery_state(score):
    return "idle" if score is None else "good" if score >= recovery.RECOVERED else "warn" if score >= recovery.RUN_DOWN else "bad"


def recovery_ring(day, hrv, rhr, sleep):
    score, parts = recovery_score(day, hrv, rhr, sleep)
    nights = sum(hrv.get(day - timedelta(n)) is not None for n in range(1, BASE + 1))
    if score is None:
        why = "No reading for today yet" if rhr.get(day) is None and hrv.get(day) is None else "Still learning your baseline"
        return Ring(value="–", share=0, state="idle", word="No score", note=why)
    missing = [k for k in WEIGHTS if k not in parts]
    note = "From " + ", ".join(parts)
    if "HRV" in missing and nights < FEWEST:
        note += f". HRV joins after {FEWEST} nights ({nights} so far)"
    return Ring(value=f"{score}%", share=score / 100, state=recovery_state(score), note=note,
                word={"good": "Recovered", "warn": "Partly recovered", "bad": "Run down"}[recovery_state(score)])


def readings(wellness, health):
    """(HRV, resting heart rate, sleep), each {day: value}."""
    field = max(("hrvSDNN", "hrv"), key=lambda f: sum(getattr(r, f) is not None for r in wellness))     # two scales: never mixed
    hrv, rhr = ({r.id: v for r in wellness if (v := getattr(r, f)) is not None} for f in (field, "restingHR"))
    return hrv, rhr, {r.id: h.sleep for r in wellness if (h := health.get(str(r.id))) and h.sleep}


# ---------- strain and form ----------

def strain_ring(done, planned, fitness):
    """Today's load against today's plan. On a day without one, against a usual day, which is what fitness is."""
    value = f"{done:.0f}"
    if planned:
        x = done / planned
        state, word = (("info", "To do" if not done else "Under way") if x < 0.85 else ("good", "On target") if x <= 1.15
                       else ("warn", "Above plan") if x <= 1.5 else ("bad", "Far above plan"))
        return Ring(value=value, share=min(1, x), state=state, word=word, note=f"Load, of {planned:.0f} planned")
    x = done / max(fitness or 0, 20)
    state, word = ("good", "Resting" if not done else "Light day") if x <= 0.5 else ("warn", "Not much rest") if x <= 1 else ("bad", "Hard for a rest day")
    return Ring(value=value, share=min(1, x), state=state, word=word, note="Load, on a day without a plan")


def form_zone(form):
    """Intervals.icu's zones."""
    return (("idle", "Losing fitness") if form > 25 else ("fresh", "Fresh") if form > 5 else ("idle", "Grey zone") if form >= -5
            else ("good", "Optimal training") if form >= -30 else ("bad", "High risk"))


def form_ring(form):
    if form is None:
        return Ring(value="–", share=0, state="idle", word="No data", note="Needs fitness from Intervals.icu")
    state, word = form_zone(form)
    return Ring(value=f"{round(form):+d}" if round(form) else "0", share=_clamp((form + 40) / 65, 0.02, 1), state=state, word=word, note="Fitness minus fatigue")


def warning(day, rhr, form):
    """Shown when the heart says ill or overdone and the training agrees."""
    past = [v for n in range(1, BASE + 1) if (v := rhr.get(day - timedelta(n))) is not None]
    if form is None or form >= -25 or rhr.get(day) is None or len(past) < FEWEST or rhr[day] <= mean(past) + 5:
        return None
    return f"Resting heart rate is {rhr[day] - mean(past):.0f} bpm above your average and your form is {form:.0f}. You may be overdoing it or getting ill: take it easy today."


# ---------- the page ----------

def vital(values, day, unit, better, steps, floor):
    """The newest reading of the last three days against the 30 days before it."""
    when = next((day - timedelta(n) for n in range(3) if values.get(day - timedelta(n)) is not None), None)
    if not when:
        return Vital(value=None, unit=unit, state="idle", word="No recent reading")
    now, base = values[when], baseline(values, when)
    if not base:
        have = sum(values.get(when - timedelta(n)) is not None for n in range(1, BASE + 1))
        return Vital(value=now, unit=unit, day=when, state="idle", word=f"Baseline after {FEWEST} days ({have} so far)")
    change = round(now) - round(base[0])
    off = better * (now - base[0]) / (max(base[1], floor) if steps == "sd" else 1)
    lows = (-0.5, -1.5) if steps == "sd" else steps
    state = "good" if off >= lows[0] else "warn" if off >= lows[1] else "bad"
    return Vital(value=now, unit=unit, day=when, base=base[0], state=state, word=f"{change:+d} against your {base[0]:.0f} average" if change else f"Same as your {base[0]:.0f} average")


def ramp_vital(ramp):
    if ramp is None:
        return Vital(value=None, unit="a week", state="idle", word="Needs a week of fitness")
    state, word = (("bad", "Building too fast") if ramp > 8 else ("warn", "Building fast") if ramp > 5 else ("good", "Building steadily") if ramp >= 0.5
                   else ("idle", "Holding steady") if ramp > -1.5 else ("idle", "Easing off"))
    return Vital(value=ramp, unit="a week", state=state, word=word)


def dials(d, today, planned, vo2):
    """The status row: what today asks for, where the week stands, and the two slow numbers."""
    now = next((x for x in reversed(d.days) if x.fitness is not None), None)
    fitness = now.fitness if now else None
    size = planned / max(fitness or 0, 20)
    out = [Dial(title="Planned today", value=f"{planned:.0f}", share=_clamp(size / 2.5, 0, 1), state="info" if planned else "idle",
                word="Rest day" if not planned else "Light day" if size < 0.7 else "Usual day" if size <= 1.4 else "Big day",
                note="Training load" if not planned or not fitness else f"Load, {size:.1f} times a usual day")]
    monday = today - timedelta(today.weekday())
    week = next((w for w in d.weeks if w.start == monday), None)
    done = sum(x.load or 0 for x in d.days if x.day >= monday)
    share = done / week.target if week and week.target else 0
    out.append(Dial(title="This week", value=f"{done:.0f}", share=_clamp(share, 0, 1), state="idle" if not share else "info" if share < 0.85 else "good" if share <= 1.15 else "warn",
                    word=f"{share:.0%} of target" if week and week.target else "No target", note=f"Load, of {week.target:.0f}" if week and week.target else "Load so far"))
    if fitness is None:
        out.append(Dial(title="Fitness", value="–", share=0, state="idle", word="No data"))
    else:
        peak = max(x.fitness for x in d.days if x.fitness is not None)
        before = next((x.fitness for x in d.days if x.day == now.day - timedelta(28)), None)
        rise = None if before is None else round(fitness) - round(before)
        out.append(Dial(title="Fitness", value=f"{fitness:.0f}", share=_clamp(fitness / peak, 0, 1) if peak else 0, state="info",
                        word="Peak of 90 days" if fitness >= 0.99 * peak else f"{fitness / peak:.0%} of 90-day peak",
                        note=f"Fatigue {now.fatigue:.0f}" + ("" if rise is None else f", {rise:+d} in 4 weeks" if rise else ", same as 4 weeks ago")))
    if not vo2:
        out.append(Dial(title="VO2 max", value="–", share=0, state="idle", word="No data", note="Comes from your watch through Apple Health"))
    else:
        last = max(vo2)
        first = min(k for k in vo2)
        rise = vo2[last] - vo2[first]
        out.append(Dial(title="VO2 max", value=f"{vo2[last]:.0f}", share=_clamp((vo2[last] - 25) / 40, 0.02, 1), state="info",
                        word="First reading" if first == last else "Unchanged" if abs(rise) < 0.5 else f"{rise:+.1f} since {first:%b} {first.day}",
                        note=f"Watch estimate, {last:%b} {last.day}"))
    return out


def build(today, wellness, health, done, recorded, planned, ahead, summary, targets, activities, days=90):
    """done: today's load with gym effort counted; recorded: as Intervals.icu has it. ahead: {coming day: planned load}."""
    rows = {r.id: r for r in wellness}
    nights = {k: health.get(str(k), HealthDay()) for k in rows}
    hrv, rhr, sleep = readings(wellness, health)

    curve = {d: (r.ctl, r.atl) for d, r in rows.items() if d < today and r.ctl is not None and r.atl is not None}
    last = curve.get(today - timedelta(1))                # today's own row already counts what is only planned
    if last:
        curve[today] = recovery.step(last, recorded)
    out = []
    for n in range(days - 1, -1, -1):
        d = today - timedelta(n)
        fit, tired = curve.get(d, (None, None))
        week = [v for k in range(7) if (v := hrv.get(d - timedelta(k))) is not None]
        night = nights.get(d, HealthDay())
        load = recorded if d == today else getattr(rows.get(d), "ctlLoad", None)
        out.append(DashDay(day=d, fitness=fit, fatigue=tired, form=None if fit is None else fit - tired, load=load, hrv=hrv.get(d),
                           hrv_week=mean(week) if len(week) >= 2 else None, resting_hr=rhr.get(d), sleep=night.sleep, deep=night.deep,
                           rem=night.rem, core=night.core, awake=night.awake, recovery=recovery_score(d, hrv, rhr, sleep)[0]))
    coming = []
    if last:
        now = recovery.step(last, max(recorded, planned))
        for d in sorted(ahead):
            now = recovery.step(now, ahead[d])
            coming.append(DashDay(day=d, fitness=now[0], fatigue=now[1], form=now[0] - now[1], load=ahead[d]))

    fitness = lambda d: curve[d][0] if d in curve else None
    ramp = fitness(today) - fitness(today - timedelta(7)) if fitness(today) is not None and fitness(today - timedelta(7)) is not None else None
    form = curve[today][0] - curve[today][1] if today in curve else None
    monday = today - timedelta(today.weekday())
    goal, weeks = {t.start: t.target for t in targets}, []
    for n in range(-7, 5):
        start = monday + timedelta(7 * n)
        by = {c.category: c.training_load or 0 for c in (summary[start].byCategory or [])} if start in summary else {}
        weeks.append(DashWeek(start=start, run=by.get("Run", 0), ride=by.get("Ride", 0), target=goal.get(start)))
    recent = [a for a in activities if a.start_date_local[:10] > str(today - timedelta(28))]
    timed = [a.icu_hr_zone_times for a in recent if any(a.icu_hr_zone_times or ())]
    zones = [round(sum(z[i] for z in timed if len(z) > i) / 60) for i in range(max(map(len, timed), default=0))]
    return Dashboard(recovery=recovery_ring(today, hrv, rhr, sleep), strain=strain_ring(done, planned, fitness(today)), form=form_ring(form),
                     alert=warning(today, rhr, form), days=out, ahead=coming, weeks=weeks, zones=zones, zones_from=len(timed), zones_of=len(recent),
                     resting_hr=vital(rhr, today, "bpm", -1, (-2, -5), 2), hrv=vital(hrv, today, "ms", 1, "sd", 3), ramp=ramp_vital(ramp))
