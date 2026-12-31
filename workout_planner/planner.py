"""Turn the existing weekly targets into dated sessions. Pure functions, no network."""
from collections import defaultdict
from datetime import date, timedelta

from . import library as lib
from .models import ProgramWeek, Race, RaceDay, RaceView, Season, Session, Week, WeekTotals
from .strength import LiftBook, SESSIONS

D = date.fromisoformat


def _monday(d):
    return d - timedelta(d.weekday())


def parse_weeks(events):
    targets, phases, recovery = defaultdict(dict), [], set()
    for e in events:
        if e.category == "TARGET" and e.load_target is not None:
            targets[e.day][e.type] = e.load_target
        elif e.category == "PLAN":
            phases.append((e.day, D(e.end_date_local[:10]), (e.tags or ["Base"])[0]))
        elif e.category == "NOTE" and e.name == "Recovery Week":
            recovery.add(e.day)
    return [Week(start=s, phase=next((p for a, b, p in phases if a <= s < b), "Unknown"), recovery=s in recovery,
                 run_target=t.get("Run", 0), ride_target=t.get("Ride", 0)) for s, t in sorted(targets.items())]


RACES = {goal: Race(sport=sport, metres=metres) for goal, sport, metres in (
    ("5k", "Run", 5000), ("10k", "Run", 10000), ("half", "Run", 21097), ("marathon", "Run", 42195), ("ride", "Ride", 100000))}
# Days without hard sessions after each race. Research gives no firm numbers here: these are common coaching practice.
RECOVERY = {"5k": 3, "10k": 5, "half": 7, "marathon": 14, "ride": 4, "long-ride": 7}


def read_races(events, start, goal=None, race_day=None):
    """The races ahead, by date. The one from the sign-up form counts unless the calendar has a race that week."""
    out = [RaceDay(sport=e.type, metres=e.distance or 0, day=e.day, name=e.name or "Race", priority=e.category[-1], seconds=e.moving_time or None)
           for e in events if e.category in ("RACE_A", "RACE_B", "RACE_C") and e.type in ("Run", "Ride") and e.day >= start]
    if goal in RACES and race_day and race_day >= start and _monday(race_day) not in {_monday(r.day) for r in out if r.priority != "C"}:
        out.append(RaceDay(**RACES[goal].model_dump(), day=race_day, name="Your race"))
    return sorted(out, key=lambda r: r.day)


def key_race(races):
    """What the season builds towards: the highest priority, and of several the last."""
    return min(races, key=lambda r: (r.priority, -r.day.toordinal()), default=None)


def goal_speeds(races):
    """{"half" or "marathon": m/s} for the next race of that distance with a target time."""
    out = {}
    for r in races:
        if r.kind in ("half", "marathon") and r.sport == "Run" and r.seconds:
            out.setdefault(r.kind, r.metres / r.seconds)
    return out


def blend(weeks, races):
    """Towards a running race, move a little of the riding to running each week. The combined load stays as written.

    Up to 76% running, or 66% while a cycling race is less than eight weeks away.
    """
    key = key_race([r for r in races if r.priority != "C"])
    if not key or key.sport != "Run":
        return weeks
    out, moved = [], 0
    for w in weeks:
        if not (w.run_target and w.ride_target) or w.start > key.day:
            out.append(w)
            continue
        written = w.run_target / w.target
        riding = any(r.sport == "Ride" and r.priority != "C" and 0 <= (r.day - w.start).days < 56 for r in races)
        if not w.recovery:
            moved += 0.02
        share = max(written, min(0.66 if riding else 0.76, written + moved))
        run = round(w.target * share)
        out.append(w.model_copy(update={"run_target": run, "ride_target": w.target - run}))
    return out


def taper(weeks, races):
    """Before the key race and every A race: at most 75%, then 60%, then 50% of the biggest recent week. Hard sessions stay, but shorter.

    Meta-analyses (Bosquet 2007, Wang 2023) favour about two weeks with 41-60% less volume and the same intensity.
    """
    key = key_race(races)
    marks = [r for r in races if r.priority == "A" or r == key and r.priority == "B"]
    out = []
    for w in weeks:
        for r in marks:
            left = (_monday(r.day) - w.start).days // 7
            most = {0: 0.5, 1: 0.6, 2: 0.75}.get(left) if r.kind in ("half", "marathon", "long-ride") else {0: 0.5, 1: 0.75}.get(left)
            if most:
                peak = max((x.target for x in weeks if 0 < (_monday(r.day) - x.start).days // 7 <= 8), default=w.target)
                f = min(1, most * peak / w.target)
                w = w.model_copy(update={"run_target": round(w.run_target * f), "ride_target": round(w.ride_target * f)})
        out.append(w)
    return out


def fit(week, cfg, first):
    """The week scaled down if it needs more hours than the athlete has; load per hour as in easy training."""
    plan = cfg.plan
    hours = min(plan.max_weekly_hours, plan.start_weekly_hours + 0.25 * ((week.start - first).days // 7))
    hours = max(1, hours - sum(SESSIONS[g].minutes for g in cfg.gym) / 60)
    need = week.run_target / 63 + week.ride_target / 46
    f = min(1, hours / need) if need else 1
    return week.model_copy(update={"run_target": round(week.run_target * f), "ride_target": round(week.ride_target * f)})


def season(events, cfg, speed, start, today, recent=(0, 0), can_run=True, goal=None, race_day=None):
    """The weekly targets and what to do in each week.

    recent: average weekly (run, ride) load of the last four weeks. goal and race_day: from the sign-up form, used unless
    the calendar already has a race that week.
    """
    first = _monday(start)
    races = [r for r in read_races(events, start, goal, race_day) if can_run or r.sport == "Ride"]
    weeks = [w for w in parse_weeks(events) if w.start >= first and w.target]
    source = "plan" if any(w.start + timedelta(7) > today for w in weeks) else "recent"
    if source == "recent":
        key = key_race([r for r in races if r.priority != "C"])
        weeks = own_weeks(first, _monday(today), *recent, can_run, key and key.day)
    if not can_run:                          # paces cannot be given, so only the rides are planned
        weeks = [w.model_copy(update={"run_target": 0}) for w in weeks]
    main = {}
    for r in sorted((r for r in races if r.priority != "C"), key=lambda r: (r.priority, r.day)):
        main.setdefault(_monday(r.day), r)
    ahead, targets = sorted(main.values(), key=lambda r: r.day), weeks
    if source == "plan" and cfg.plan.profile == "marathon":
        weeks = blend(weeks, ahead)
    weeks = [fit(w, cfg, first) for w in weeks]
    if source == "plan":
        weeks = taper(weeks, ahead)          # after fitting, so it is measured against what is really trained
    return Season(weeks=weeks, program=derive(weeks, ahead, speed), races=main, small=[r for r in races if r.priority == "C"],
                  source=source, first=first, targets=targets)


def explain(season, today):
    """How the plan treats each race ahead."""
    races = sorted([*season.races.values(), *season.small], key=lambda r: r.day)
    key, out = key_race(list(season.races.values())), []
    for r in races:
        easy = RECOVERY[r.kind]
        if r.priority == "C":
            about = f"Trained through: an easy day before it and {easy // 2} easy days after."
        elif r == key or r.priority == "A":
            about = f"{'The season builds towards it' if r == key else 'A full goal race'}: less volume in the last weeks, then {easy} days without hard sessions."
        else:
            about = f"A stepping stone: an easier race week, then {easy} days without hard sessions."
        if r.day >= today:
            out.append(RaceView(day=r.day, name=r.name, priority=r.priority, target=r.target, about=about))
    return out


def own_weeks(first, monday, run, ride, can_run, race_day=None):
    """Without an annual plan: 5% more than the last four weeks, building for three weeks and easing in the fourth.

    Towards a race: base, then eight weeks of build and a two-week taper.
    """
    run, ride = (x if x >= 20 else 0 for x in (run if can_run else 0, ride))
    if not run and not ride:
        run, ride = (70, 0) if can_run else (0, 70)      # about 70 easy minutes a week to start from
    out = []
    race = _monday(race_day) if race_day and race_day >= monday else None
    for n in range((max(monday + timedelta(84), race or monday) - first).days // 7 + 1):
        start = first + timedelta(7 * n)
        easy, ahead = n % 4 == 3, max(0, (start - monday).days // 7)
        left = (race - start).days // 7 if race and start <= race else 99
        phase = "Peak" if left < 2 else "Build" if left < 10 else "Base"
        easy = easy and phase != "Peak"
        grow = min(2, 1.05 ** (ahead + 1)) * (0.7 if easy else {0: 0.5, 1: 0.75}.get(left, 1))
        out.append(Week(start=start, phase=phase, recovery=easy, run_target=round(run * grow), ride_target=round(ride * grow)))
    return out


FOCUS = {"Build": ("threshold", "vo2_4x4", "tempo_long"), "Peak": ("sharpen",)}
BASE = ("strides", "tempo_short", "vo2_1min")
# With a running race ahead, far out: hills (strength at speed), then VO2 max in repeats of 3 minutes or more, 15 minutes in total.
# Those raise VO2 max most (Wen 2019, Helgerud 2007); six weeks of hard hill repeats made runners about 2% faster over 5 km (Barnes 2013).
FAR = ("hills", "vo2", "tempo_short", "vo2_4x4")
SOON = ("vo2", "hills", "threshold", "vo2_4x4", "threshold_long")            # by week, from ten weeks out
# The key run by the next running race: from ten weeks out, in the last weeks, and in the taper. Threshold and VO2 max first, then race
# pace: in Filipas 2022 that order (pyramidal, then polarised) did better than either kind alone or the reverse.
TOWARDS = {"5k": (("hills", "threshold", "vo2", "speed_30s"), ("vo2_4x4", "vo2_1min"), "vo2_1min"),
           "10k": (SOON, ("vo2_4x4", "threshold"), "vo2_1min"),
           "half": (SOON, ("half_10", "vo2_4x4", "half_20", "threshold"), "half_10"),
           "marathon": (SOON, ("hills", "mp", "threshold", "mp", "vo2_4x4"), "sharpen")}
LATE = {"5k": 4, "10k": 4, "half": 5, "marathon": 7}
LONGEST = {"5k": 10, "10k": 12, "half": 13, "marathon": 18}       # long run, miles
# Its share of the week's running. On three or four runs a week, a half or marathon needs a large one: longer long runs went with
# faster finishes in recreational runners, and a longest run under 25 km with slower marathons (Fokkema 2020).
SHARE = {"5k": 0.38, "10k": 0.42, "half": 0.55, "marathon": 0.68}


def derive(weeks, races, speed):
    """One programme row per week from the athlete's own targets, phases, recovery weeks and races."""
    per_mile = lib.long_run(speed, 10).load / 10
    three_hours = 195 * 60 * speed * 0.795 / lib.MILE            # past about 3 h 15 a long run costs more than it gives
    runs = [r for r in races if r.sport == "Run"]
    peak = min(three_hours, max((LONGEST[r.kind] for r in runs), default=12))
    out, hard, best = {}, 0, None
    for n, w in enumerate(weeks):
        until = lambda r: (_monday(r.day) - w.start).days // 7
        near = {until(r): r for r in reversed(races) if until(r) >= 0}
        goal = next((r for r in runs if until(r) >= 0), None) if w.run_target else None
        left = until(goal) if goal else 99
        share = max((SHARE[r.kind] for r in runs if 0 <= until(r) <= 24), default=0.38)
        miles = min(peak, max(3, share * w.run_target / per_mile))
        if best:
            miles = min(miles, max(best + 1, best * 1.1))
        miles = round(miles * 2) / 2
        best = max(best or 0, miles)
        # Hard work needs a base under it: below these loads, or in an easy week, it stays easy.
        if 0 in near:
            focus = "race"
        elif left == 1 and max(w.run_target, w.ride_target) >= 70:
            focus = TOWARDS[goal.kind][2]
        elif w.recovery or max(w.run_target, w.ride_target) < 110:
            focus = "hill_sprints" if goal and w.recovery and n > 2 and w.run_target >= 110 else "strides"
        else:
            late = left <= 10 and left <= LATE[goal.kind]
            options = TOWARDS[goal.kind][late] if left <= 10 else FAR if goal else FOCUS.get(w.phase, BASE)
            if n < 2 and options in (BASE, FAR):         # the first two weeks open gently
                focus = "strides"
            else:
                focus, hard = options[(-left if late else 10 - left if left <= 10 else hard) % len(options)], hard + 1
        riding = any(r.sport == "Ride" and 1 <= until(r) <= 8 for r in races)
        vo2_ride = (w.ride_target >= 110 and not w.recovery and left > 1
                    and (w.phase == "Build" and focus == "threshold" or riding and focus in ("strides", "tempo_short", "threshold", "hills")))
        mp = 0
        if goal and goal.kind == "marathon" and 3 <= left <= 9 and not w.recovery and focus not in ("mp", "race") and miles >= 10:
            mp = round(0.35 * miles)
        stage = ("recovery" if w.recovery else "taper" if w.phase == "Peak" or 0 in near else
                 "maintain" if w.phase == "Build" else "volume" if n % 14 < 6 else "strength" if n % 14 < 9 else "heavy")
        strides = 4 if goal and n > 1 and not w.recovery and focus != "race" and w.run_target >= 130 else 0
        out[w.start] = ProgramWeek(share=w.run_target / w.target, miles=miles, mp=mp, focus=focus, vo2_ride=vo2_ride, stage=stage, strides=strides,
                                   long_ride=riding and not vo2_ride)
    return out


def generate(plan, cfg, speed, start, book=None):
    book, out = book or LiftBook(), []
    for week in plan.weeks:
        out += [s for s in _week(week, plan, cfg, speed, book) if s.day >= start]
    around_races(out, [*plan.races.values(), *plan.small], speed)
    best = None                                  # a long run that made way for a race must not turn the next one into a jump
    for s in sorted((s for s in out if s.workout.kind == "long_run"), key=lambda s: s.day):
        miles = s.workout.km * 1000 / lib.MILE
        if best and miles > best + 1.6:
            s.workout = lib.long_run(speed, round((best + 1.5) * 2) / 2)
        best = max(best or 0, s.workout.km * 1000 / lib.MILE)
    return spare(out, plan, cfg.avoid, speed, book)


def around_races(sessions, races, speed):
    """Nothing hard in the two days before a race or while recovering from it, and a shorter long run in the week before.

    A C race only gets the day before and half the recovery. Nothing else of its sport is planned that day.
    """
    days, key = {r.day for r in races}, key_race(races)
    sessions[:] = [s for s in sessions if s.day not in days or s.workout.sport not in ("Run", "Ride")]
    for r in races:
        before, after = (1, RECOVERY[r.kind] // 2) if r.priority == "C" else (2, RECOVERY[r.kind])
        for s in sessions:
            left, w = (r.day - s.day).days, s.workout
            if w.hard and -after <= left <= before:
                s.workout = lib.easy_run(speed, 30) if w.sport == "Run" else lib.ride(40)
            elif w.kind == "easy_run" and len(w.blocks) > 1 and -after <= left < 0:       # no sprints on tired legs either
                s.workout = lib.easy_run(speed, w.minutes)
            elif w.kind == "long_run" and r.priority != "C" and 0 < left <= (9 if r == key or r.priority == "A" else 4):
                s.workout = lib.long_run(speed, max(3, round(w.km * 1000 / lib.MILE * 0.65)))
            elif w.kind == "gym_legs" and 0 < left <= (2 if r.priority == "C" else 4):
                s.workout = lib.mobility()


def spare(sessions, season, avoid, speed, book):
    """Leave out what the athlete says an injury does not allow."""
    for s in sessions:
        w = s.workout
        if w.sport == "Run" and "runs" in avoid:
            s.workout = lib.ride(min(90, w.minutes))
        elif w.sport == "Run" and "fast-runs" in avoid and w.kind != "long_run":
            s.workout = lib.easy_run(speed, min(40, w.minutes))
        elif w.kind == "gym_legs" and "heavy-legs" in avoid:
            s.workout = lib.mobility()
        elif w.kind == "gym_pull" and "heavy-legs" in avoid:
            s.workout = lib.strength("pull", season.stage(s.day), book, s.day, light_legs=True)
    return sessions


def pick(choice, day, speed, book, stage="volume", minutes=None, miles=None):
    """Build a session from the pool for a given day."""
    if choice in ("push", "pull", "legs"):
        return lib.strength(choice, stage, book, day)
    return lib.POOL[choice][1](speed, minutes, miles)


def _week(week, season, cfg, speed, book):
    days, plan = cfg.days, cfg.plan
    out = []
    add = lambda day, slot, w: out.append(Session(day=day, slot=slot, workout=w))
    row = season.program[week.start]
    miles, mp, focus, vo2_ride, stage = row.miles, row.mp, row.focus, row.vo2_ride, row.stage
    at = lambda name: week.start + timedelta(getattr(days, name))

    def gym(which):
        if which in cfg.gym:
            add(at(which), "gym", lib.strength(which, stage, book, at(which)))

    if focus == "race":
        _race_week(week, season, speed, book, at, add, cfg.gym)
        return out

    number = (week.start - season.first).days // 7
    limit = min(plan.max_weekly_hours, plan.start_weekly_hours + 0.25 * number)
    if not week.run_target:
        _ride_week(week, focus, limit, number, at, add, gym)
        return out
    per_min = 0.795**2 * 100 / 60
    strides_min = max(20, min(40, 0.3 * week.run_target / per_min))
    if focus in ("strides", "hill_sprints"):
        n = 6 if strides_min >= 30 else 4
        quality = lib.easy_run(speed, strides_min, **({"strides": n} if focus == "strides" else {"hills": n}))
    else:
        quality = lib.quality_run(speed, focus)
    long = lib.long_run(speed, miles, mp)
    as_written = plan.profile == "as_written"
    run_goal = week.run_target
    if as_written:                           # the long run may not swallow a small run target
        while miles > 6 and long.load > 0.55 * run_goal:
            miles, mp = miles - 0.5, 0
            long = lib.long_run(speed, miles)
    add(at("quality"), "run", quality)
    add(at("long"), "run", long)

    remaining = run_goal - quality.load - long.load
    extra = (number >= 6 and not week.recovery and week.phase != "Peak" and remaining / per_min >= 50)
    minutes = max(25, min(60, remaining / per_min / (2 if extra else 1)))
    if remaining / per_min >= 15 or not as_written and miles >= 8:      # a long run needs more than one other run beside it
        add(at("easy"), "run", lib.easy_run(speed, minutes, strides=row.strides))
    if extra:
        add(at("extra_easy"), "run", lib.easy_run(speed, minutes))
    gym("push")
    gym("pull")
    gym("legs")
    add(at("rest"), "mobility", lib.mobility(focus="lower" if number % 2 else "upper"))

    # Rides fill what is left of the combined target, bounded by time, never by intensity.
    used = sum(s.workout.load for s in out)
    left = limit * 60 - sum(s.workout.minutes for s in out)
    goal = week.ride_target if as_written else week.target - used
    total = min(left, goal / 46 * 60) if week.ride_target else 0
    if total >= 20 and total < 60:           # too little for two rides
        add(at("ride"), "ride", lib.ride(total))
    elif total >= 60:
        first = lib.vo2_ride() if vo2_ride and total > 100 else lib.ride(min(45, total / 2) if row.long_ride else max(min(60, total / 2), total * 0.35))
        add(at("ride"), "ride", first)
        add(at("ride_long"), "ride", lib.ride(max(30, min(plan.max_ride_minutes, total - first.minutes))))
    return out


def _race_week(week, season, speed, book, at, add, gym):
    """Short and sharp before the race, easy after it."""
    race, runs, keep = season.races[week.start], week.run_target > 0, lambda name, least: (race.day - at(name)).days >= least
    taper = TOWARDS[race.kind][2] if race.sport == "Run" and week.run_target >= 50 and keep("quality", 4) else None
    if keep("quality", 2):
        add(at("quality"), *(("run", lib.quality_run(speed, taper) if taper else lib.easy_run(speed, 35, strides=4)) if runs else ("ride", lib.ride(40))))
    if runs and keep("easy", 2):
        add(at("easy"), "run", lib.recovery_run(speed, 25))
    if week.ride_target and keep("ride", 2):
        add(at("ride"), "ride", lib.ride(30))
    if keep("rest", 2):
        add(at("rest"), "mobility", lib.mobility(15))
    if race.priority != "A":                 # a stepping stone does not stop the upper-body work
        for which in ("push", "pull"):
            if which in gym and keep(which, 4):
                add(at(which), "gym", lib.strength(which, "recovery", book, at(which), light_legs=True))
    if race.day > week.start:
        add(race.day - timedelta(1), *(("run", lib.easy_run(speed, 20, strides=3)) if runs and race.sport == "Run" else ("ride", lib.ride(25))))
    if runs and (at("long") - race.day).days >= 3:
        add(at("long"), "run", lib.easy_run(speed, 30))
    if week.ride_target and (at("ride_long") - race.day).days >= 2:
        add(at("ride_long"), "ride", lib.ride(45))


def _ride_week(week, focus, limit, number, at, add, gym):
    """A week without running: one hard ride, a long one and an easy one."""
    if focus in ("strides", "hill_sprints", "tempo_short"):
        first = lib.ride(60, tempo=focus == "tempo_short")
    else:
        first = lib.threshold_ride() if focus in ("threshold", "tempo_long", "sharpen") else lib.vo2_ride()
    for which in ("push", "pull", "legs"):
        gym(which)
    add(at("rest"), "mobility", lib.mobility(focus="lower" if number % 2 else "upper"))
    minutes = min(week.ride_target / 46, limit) * 60
    if minutes < 110:
        add(at("quality"), "ride", lib.ride(max(30, minutes / 2)))
        return add(at("long"), "ride", lib.ride(max(30, minutes / 2)))
    rest = max(60, (week.ride_target - first.load) / 46 * 60)
    rest = min(rest, limit * 60 - first.minutes)
    add(at("quality"), "ride", first)
    add(at("ride"), "ride", lib.ride(max(30, min(120, rest * 0.4))))
    add(at("long"), "ride", lib.ride(max(45, min(240, rest * 0.6))))


def weekly_rows(weeks, sessions):
    by = defaultdict(list)
    for s in sessions:
        by[_monday(s.day)].append(s)
    rows = []
    for w in weeks:
        ws = [s.workout for s in by[w.start]]
        tot = lambda attr, *sports: sum(getattr(x, attr) for x in ws if x.sport in sports)
        rows.append(WeekTotals(week=w, run_km=tot("km", "Run"), run_min=tot("minutes", "Run"), ride_min=tot("minutes", "Ride"),
                         strength_min=tot("minutes", "WeightTraining"), mobility_min=tot("minutes", "Workout"),
                         run_load=tot("load", "Run"), ride_load=tot("load", "Ride"),
                         long_km=max((x.km for x in ws if x.kind == "long_run"), default=0),
                         total_min=sum(x.minutes for x in ws)))
    return rows


def check(sessions):
    """Rules that must hold for any schedule, generated or adapted."""
    problems, by = [], defaultdict(list)
    for s in sessions:
        by[s.day].append(s.workout)
    for day, ws in sorted(by.items()):
        nxt = by.get(day + timedelta(1), [])
        hard_run = lambda xs: any(x.hard and x.sport == "Run" for x in xs)
        if hard_run(ws) and hard_run(nxt):
            problems.append(f"{day}: hard runs on consecutive days")
        if any(x.sport == "WeightTraining" and x.leg_stress for x in ws) and hard_run(nxt):
            problems.append(f"{day}: heavy leg strength the day before a key run")
        if any(x.hard and x.sport == "Ride" for x in ws) and hard_run(nxt):
            problems.append(f"{day}: hard ride the day before a key run")
    keys = [s.key for s in sessions]
    if len(keys) != len(set(keys)):
        problems.append("duplicate session keys")
    return problems
