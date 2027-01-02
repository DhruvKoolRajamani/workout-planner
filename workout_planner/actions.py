"""Everything the athlete can do. The CLI, the HTTP API and the web page all call these.

Each action checks its input, changes the state, saves it and pushes the result. A refused
action raises Refused and changes nothing.
"""
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from . import health, library as lib
from . import planner, recovery, strength, sync, travel, weather
from .adapt import LOAD_PER_HOUR, _monday, impromptu_load
from .app import App
from .config import athlete_config
from .models import (Checked, Activity, Added, CalendarView, Card, Counts, DayWeather, Entry, ExtraSport, GymLine, Illness, LiftLog, LiftView, Option,
                     Outcome, Pick, PlannedEvent, RestDay, SeasonWeek, SettingsView, Trip, TripPlan, View, Wellness)

D = date.fromisoformat
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
GYM = ("push", "pull", "legs")
RUNS = [k for k in lib.POOL if k.endswith("run") or k in ("strides", "vo2-4x4", "vo2-5x3", "speed-30s", "hill-sprints", "threshold-long", "half-pace", "hills")]
MINE = "your choice"
FTP = ("ftp-test-20", "ftp-test-ramp")
EXERCISES = [*strength.MAIN, *strength.ACC]


class Refused(ValueError):
    """The request cannot be done, with a reason fit to show the athlete."""

    def __init__(self, message, can_force=False):
        super().__init__(message)
        self.can_force = can_force


def checked(model, **fields):
    """Build a model from what the athlete typed; a mistake is told in words."""
    try:
        return model(**fields)
    except ValidationError as e:
        x = e.errors()[0]
        where, what = " ".join(str(p) for p in x["loc"]).replace("_", " "), x["msg"].removeprefix("Value error, ")
        raise Refused(f"{where.capitalize()}: {what[0].lower()}{what[1:]}." if where else what + ".")


def parse_day(text, today):
    if isinstance(text, date):
        return text
    t = text.lower()
    if t in ("today", "tomorrow", "yesterday"):
        return today + timedelta({"today": 0, "tomorrow": 1, "yesterday": -1}[t])
    if t[:3] in DAYS and not t[0].isdigit():
        return today + timedelta((DAYS.index(t[:3]) - today.weekday()) % 7)
    try:
        return D(t)
    except ValueError:
        raise Refused(f"Cannot read the date {text!r}. Use today, tomorrow, sat or YYYY-MM-DD.")


def entry(sets, rpe=None):
    try:
        return Entry(sets=sets, rpe=rpe)
    except ValidationError:
        raise Refused("Give at least one set, with 1-100 reps and a weight up to 1000 lb. RPE goes from 1 to 10.")


def parse_sets(tokens):
    """135x8 135x7 @8 as an Entry. Bodyweight is written bwx6."""
    sets, rpe = [], None
    for t in tokens:
        if m := re.fullmatch(r"@(\d+(?:\.5)?)", t):
            rpe = float(m[1])
        elif m := re.fullmatch(r"(bw|\d+(?:\.\d+)?)x(\d+)", t.lower()):
            sets.append((0 if m[1] == "bw" else float(m[1]), int(m[2])))
        else:
            raise Refused(f"Cannot read {t!r}. Write sets as 135x8 135x7, bodyweight as bwx6, effort as @8.")
    return entry(sets, rpe)


def find(app, day, slot=None, choice=None, past=False):
    here = [s for s in app.chosen() if s.day == day and (slot is None or s.slot == slot)]
    if len(here) > 1 and choice:       # a gym choice replaces the gym session, a run or ride the other one
        same = [s for s in here if (s.slot == "gym") == (choice in GYM)]
        here = same or here
    if len(here) > 1:
        raise Refused(f"{day} has several sessions; say which slot: " + ", ".join(s.slot for s in here))
    if not here:
        raise Refused(f"Nothing to change on {day}. Add a session there instead.")
    if day < app.today and not past:
        raise Refused("That day has passed.")
    return here[0]


def push(app, write, message=""):
    sessions, notes = app.current()
    d = sync.diff(app.window(sessions), app.events, app.state.pushed, app.today)
    out = Outcome(message=message, notes=notes, warnings=planner.check([s for s in sessions if s.day >= app.today]), kept=d.kept,
                  counts=Counts(create=len(d.create), update=len(d.update), remove=len(d.delete), same=d.same))
    if write:
        now = datetime.now(ZoneInfo(app.cfg.athlete.timezone))
        out.problems = sync.apply(app.client, d, app.state, app.save, now)
        out.written = True
    return out


def finish(app, message):
    app.save()
    return push(app, app.state.approved, message)


def selection(choice, minutes=None, miles=None, indoor=None):
    if choice not in lib.POOL:
        raise Refused(f"No workout called {choice!r}.")
    if minutes is not None and not 10 <= minutes <= 300:
        raise Refused("Minutes must be between 10 and 300.")
    if choice == "tempo-ride" and minutes is not None and minutes < 50:
        raise Refused("A tempo ride needs at least 50 minutes. Pick an easy ride for less.")
    if miles is not None and not 1 <= miles <= 20:
        raise Refused("Miles must be between 1 and 20.")
    if choice in FTP and indoor is None:      # on the trainer unless told otherwise
        indoor = True
    return Pick(pick=choice, minutes=minutes, miles=miles, indoor=indoor)


def can_do(app, choice):
    if not app.can_run and choice in RUNS:
        raise Refused("Runs need your threshold pace. Set it in Intervals.icu under Settings, Run, then reload.")
    if choice.startswith("fatigue-test-"):
        can_fatigue_test(app, choice.removeprefix("fatigue-test-").capitalize())
    if choice == "threshold-test-run":
        fast_enough(app)


def fast_enough(app):
    if {"runs", "fast-runs"} & set(app.cfg.avoid):
        raise Refused("You told the planner to leave out fast running. Change that on the Settings tab first.")


def can_fatigue_test(app, sport):
    if sport not in app.speed.tests:
        raise Refused(f"Intervals.icu is not set to look for this test. Under Settings, {sport}, Submaximal Fatigue Test, choose "
                      f"{'Pace' if sport == 'Run' else 'Power'} and make sure your {'threshold pace' if sport == 'Run' else 'FTP'} is filled in.")
    if sport == "Run":
        fast_enough(app)


def _untest(app, s):
    app.state.tests = [k for k in app.state.tests if k != s.key]


def fatigue_test(app, day, slot=None, on=True):
    """Add the submaximal fatigue test to a planned run or ride, or take it out again."""
    day = parse_day(day, app.today)
    if day < app.today:
        raise Refused("That day has passed.")
    here = [s for s in app.chosen() if s.day == day and slot in (None, s.slot) and s.workout.sport in ("Run", "Ride")]
    if not here:
        raise Refused(f"There is no run or ride on {day} to change. Add one there instead.")
    if len(here) > 1:
        raise Refused(f"{day} has several sessions; say which slot: " + ", ".join(s.slot for s in here))
    s = here[0]
    if not on:
        if s.key not in app.state.tests:
            raise Refused(f"No fatigue test was added to {s.workout.name}.")
        _untest(app, s)
        return finish(app, f"{day}: {s.workout.name} without the fatigue test")
    can_fatigue_test(app, s.workout.sport)
    if s.key in app.state.tests or not lib.can_test(s.workout):
        raise Refused(f"{s.workout.name} already holds a test, or does not start easily enough for one.")
    app.state.tests = [*app.state.tests, s.key]
    return finish(app, f"{day}: added a fatigue test to {s.workout.name}. Wear your heart-rate strap.")


def swap(app, day, choice, slot=None, minutes=None, miles=None, indoor=None):
    day = parse_day(day, app.today)
    s = find(app, day, slot, choice)
    if choice == "original":
        _untest(app, s)
        recovery.release(app.state.rests, s.key)
        app.state.choices.pop(s.key, None)
        app.state.moves.pop(s.key, None)
        _untune(app, s.key)
        return finish(app, f"{day}: back to the plan")
    can_do(app, choice)
    _untest(app, s)
    recovery.release(app.state.rests, s.key)
    app.state.choices[s.key] = selection(choice, minutes, miles, indoor)
    return finish(app, f"{day}: {s.workout.name} -> {app.build(app.state.choices[s.key], day).name}")


def _add_session(app, day, choice, auto=False):
    n = 1 + max((int(x.slot[5:]) for x in app.state.added if x.date == day), default=0)
    app.state.added.append(Added(date=day, slot=f"extra{n}", auto=auto, **choice.model_dump()))


def add(app, day, choice, minutes=None, miles=None, indoor=None):
    day = parse_day(day, app.today)
    if day < app.today:
        raise Refused("That day has passed. Log it as an unplanned session instead.")
    if day > app.until:
        raise Refused(f"The plan is only published through {app.until}. Generate the following week first.")
    if choice == "rest":
        raise Refused("A rest day cannot be added. Skip the session instead.")
    can_do(app, choice)
    _add_session(app, day, selection(choice, minutes, miles, indoor))
    return finish(app, f"{day}: added {choice}")


def skip(app, day, slot=None):
    day = parse_day(day, app.today)
    s = find(app, day, slot)
    _untest(app, s)
    recovery.release(app.state.rests, s.key)
    extra = next((x for x in app.state.added if x.date == s.origin and x.slot == s.slot), None)
    if extra:                       # an added session simply disappears
        app.state.added.remove(extra)
        app.state.choices.pop(s.key, None)
        app.state.moves.pop(s.key, None)
        return finish(app, f"{day}: removed {s.workout.name}")
    app.state.choices[s.key] = Pick(pick="rest")
    return finish(app, f"{day}: skipped {s.workout.name}. The load is dropped, not made up later.")


def _relocate(app, moves, force, message):
    if any(d < app.today for _, d in moves):
        raise Refused("Cannot move a session into the past.")
    if any(d > app.until for _, d in moves):
        raise Refused(f"The plan is only published through {app.until}. Generate the following week first.")
    before = set(planner.check(app.chosen()))
    for s, d in moves:
        recovery.release(app.state.rests, s.key)
        app.state.trips = travel.release(app.state.trips, s.key)
        if d == s.origin and not any(travel.away(t, d) for t in app.state.trips):
            app.state.moves.pop(s.key, None)
        else:
            app.state.moves[s.key] = d
        app.state.linked.pop(s.key, None)
    problems = [p for p in planner.check(app.chosen()) if p not in before]
    if problems and not force:
        raise Refused("Not moved, because: " + "; ".join(problems) + ". You can force it.", True)
    return finish(app, message)


def move(app, day, to, slot=None, force=False):
    day, to = parse_day(day, app.today), parse_day(to, app.today)
    s = find(app, day, slot, past=_monday(day) == app.monday)
    return _relocate(app, [(s, to)], force, f"Moved {s.workout.name} from {day} to {to}")


def switch(app, one, two, force=False):
    one, two = parse_day(one, app.today), parse_day(two, app.today)
    if min(one, two) < app.today:
        raise Refused("Both days must be today or later.")
    if one == two:
        raise Refused("Pick two different days.")
    moves = [(s, two if s.day == one else one) for s in app.chosen() if s.day in (one, two)]
    return _relocate(app, moves, force, f"Switched everything on {one} and {two}")


def _happened(app, day):
    day = parse_day(day, app.today)
    if day > app.today:
        raise Refused("Log a session on or after the day it happened.")
    return day


def log(app, sport, minutes, rpe, day="today", tracked=False):
    day, sport = _happened(app, day), sport.strip()
    if not 1 <= len(sport) <= 40:
        raise Refused("Name the sport in up to 40 characters.")
    if not 1 <= minutes <= 1440:
        raise Refused("Minutes must be between 1 and 1440.")
    if rpe not in LOAD_PER_HOUR:
        raise Refused("RPE must be a whole number from 1 to 10.")
    load = impromptu_load(minutes, rpe)
    app.state.impromptu.append(ExtraSport(date=day, sport=sport, minutes=minutes, rpe=rpe, load=load, tracked=tracked))
    return finish(app, f"Logged {sport} {minutes} min at RPE {rpe}: load {load}")


def delete_log(app, index, expect=None):
    """Remove one unplanned session by its position; `expect` guards against a page that is out of date."""
    if not 0 <= index < len(app.state.impromptu) or expect not in (None, app.state.impromptu[index]):
        raise Refused("That log entry no longer exists.")
    x = app.state.impromptu.pop(index)
    return finish(app, f"Removed {x.sport} from {x.date}")


def _put_lift(app, exercise, did, day):
    if exercise not in EXERCISES:
        raise Refused(f"No exercise called {exercise!r}.")
    app.state.lifts = [x for x in app.state.lifts if not (x.exercise == exercise and x.date == day)]
    app.state.lifts.append(LiftLog(date=day, exercise=exercise, sets=did.sets, rpe=did.rpe))
    app.read_lifts()


def gym_session_on(app, day):
    """push, pull or legs if one is on the calendar that day."""
    return next((s.workout.kind[4:] for s in app.chosen() if s.day == day and s.workout.kind.startswith("gym_")), None)


def _link(app, day, session):
    """Give the results of a day a gym session to live in and say which. Best first: the one planned that day, then one of the
    same kind planned that week and not done yet, which moves to the day; else a new one."""
    kind = strength.kind_of([x.exercise for x in app.state.lifts if x.date == day])
    auto = next((x for x in app.state.added if x.date == day and x.auto), None)
    if not auto and (here := gym_session_on(app, day)):
        return f", in the planned {here} session"
    kind = session or kind or "push"
    if auto:                                     # made by an earlier save today; more exercises may show it was something else
        app.state.added[app.state.added.index(auto)] = auto.model_copy(update={"pick": kind})
        return f", as an extra {kind} session"
    finished = {x.date for x in app.state.lifts} | {e.external_id for e in app.events if e.paired_activity_id}
    open_ = [s for s in app.chosen() if s.workout.kind == f"gym_{kind}" and _monday(s.day) == _monday(day)
             and app.start <= s.day <= app.until and not {s.day, s.key} & finished]
    if open_:
        s = min(open_, key=lambda s: abs((s.day - day).days))
        app.state.linked[s.key] = s.day
        recovery.release(app.state.rests, s.key)
        app.state.trips = travel.release(app.state.trips, s.key)
        app.state.moves[s.key] = day
        return f", as the {kind} session planned for {s.day:%A}"
    _add_session(app, day, Pick(pick=kind), auto=True)
    return f", as an extra {kind} session"


def gym(app, day, entries, session=None):
    """Save results; logging an exercise again on the same day replaces it.

    entries: {exercise: Entry}. session says what it was; left out, the exercises tell.
    """
    day = _happened(app, day)
    if not entries:
        raise Refused("Nothing to save. Fill in at least one set.")
    for exercise, did in entries.items():
        _put_lift(app, exercise, did, day)
    where = _link(app, day, session) if day >= app.start else ""
    return finish(app, f"Saved {len(entries)} exercise{'s' if len(entries) != 1 else ''} for {day}{where}")


def _drop_auto_session(app, day):
    """With the last result of a day gone, its session goes too, or back to where it was planned."""
    if any(x.date == day for x in app.state.lifts):
        return
    for x in [x for x in app.state.added if x.date == day and x.auto]:
        app.state.added.remove(x)
        key = f"wp:{day}:{x.slot}"
        app.state.choices.pop(key, None)
        made = app.state.pushed.get(key)
        for e in [e for e in app.events if day < app.today and made and e.external_id == key]:      # sync leaves the past alone
            if sync.fingerprint(e) == made.stored and not e.paired_activity_id:
                app.client.delete_event(e.id)
                app.events.remove(e)
                app.state.pushed.pop(key)
    for key in [k for k in app.state.linked if app.state.moves.get(k) == day]:
        before = app.state.linked.pop(key)
        if key.startswith(f"wp:{before}:"):
            app.state.moves.pop(key)
        else:
            app.state.moves[key] = before


def delete_lift(app, day, exercise):
    day = parse_day(day, app.today)
    keep = [x for x in app.state.lifts if not (x.exercise == exercise and x.date == day)]
    if len(keep) == len(app.state.lifts):
        raise Refused(f"No {exercise} logged on {day}.")
    app.state.lifts = keep
    _drop_auto_session(app, day)
    app.read_lifts()
    return finish(app, f"Removed {exercise} from {day}")


def unlog(app, day):
    day = parse_day(day, app.today)
    gone = [x for logs in (app.state.lifts, app.state.impromptu) for x in logs if x.date == day]
    if not gone:
        raise Refused(f"Nothing logged on {day}.")
    app.state.lifts = [x for x in app.state.lifts if x.date != day]
    app.state.impromptu = [x for x in app.state.impromptu if x.date != day]
    _drop_auto_session(app, day)
    app.read_lifts()
    return finish(app, f"Removed {len(gone)} log entries from {day}")


def sick(app, start="today", until=None, fever=False, note=""):
    start = parse_day(start, app.today)
    if start > app.today:
        raise Refused("The start cannot be in the future.")
    end = parse_day(until, app.today) if until else None
    if end and not start <= end <= app.today:
        raise Refused("The last day must be between the start and today. Leave it out if you are still ill.")
    if any(not x.end for x in app.state.sick):
        raise Refused("You are already marked as ill. Mark yourself well first.")
    app.state.sick.append(Illness(start=start, end=end, fever=fever, note=note[:200]))
    advice = " With a fever, do no training at all; see a doctor if it lasts or you feel chest symptoms." if fever else ""
    return finish(app, f"Ill from {start}" + (f" to {end}." if end else ". Mark yourself well when symptoms are gone.") + advice)


def well(app, last="today"):
    at = next((i for i, x in enumerate(app.state.sick) if not x.end), None)
    if at is None:
        raise Refused("You are not marked as ill.")
    last = parse_day(last, app.today)
    if not app.state.sick[at].start <= last <= app.today:
        raise Refused("The last day of symptoms must be between the start and today.")
    app.state.sick[at] = app.state.sick[at].model_copy(update={"end": last})
    return finish(app, f"Last day of symptoms {last}. Training ramps back up gradually.")


def delete_sick(app, index, expect=None):
    if not 0 <= index < len(app.state.sick) or expect not in (None, app.state.sick[index]):
        raise Refused("That illness entry no longer exists.")
    x = app.state.sick.pop(index)
    return finish(app, f"Removed the illness from {x.start}")


EVENING, NIGHT = 17, 4                           # an evening check-in fits from 5 pm, and after midnight until 4 am for the day before


def evening_day(app):
    hour = app.clock().hour
    return app.today if hour >= EVENING else app.today - timedelta(1) if hour < NIGHT else None


def feel(app, how, evening=False):
    """The check-ins of the day, morning and evening. Each decides again whether a rest day is due."""
    if how not in recovery.FEEL:
        raise Refused("Say fresh, normal, tired or exhausted.")
    day = evening_day(app) if evening else app.today
    if not day:
        raise Refused("The evening check-in is open from 5 pm.")
    name = "evening" if evening else "feel"
    setattr(app.state, name, {k: v for k, v in getattr(app.state, name).items() if k > str(app.today - timedelta(60))} | {str(day): how})
    first = app.today + timedelta(bool(app.state.evening.get(str(app.today))))      # in the evening today is done, rest day or not
    app.state.rests = {k: r for k, r in app.state.rests.items() if k < str(first) or r.why == MINE}
    app.decide_rest()
    t = app.state.tuned.get(str(app.today))
    if t and not app.over and app.signals:
        app.state.checked = None                 # it says today is harder, which no longer holds
    new = next((f" {k} is now a full rest day. {r.about}" for k, r in app.state.rests.items() if k >= str(first) and r.why != MINE), "")
    return finish(app, f"Noted: {how}. {app.feel_about}".strip() + new + (" The next hard session is easier." if app.tired else ""))


def rest_day(app, day):
    """Clear a whole day."""
    day = parse_day(day, app.today)
    if not app.today <= day <= app.until:
        raise Refused(f"Pick a day from today through {app.until}.")
    if not any(s.day == day and s.workout.sport != "Rest" for s in app.chosen()):
        raise Refused(f"Nothing is planned on {day}.")
    app.rest(day, MINE)
    return finish(app, f"{day} is now a full rest day. {app.state.rests[str(day)].about}")


def train_anyway(app, day):
    day = parse_day(day, app.today)
    r = app.state.rests.get(str(day))
    if day < app.today or not r or r.off:
        raise Refused(f"{day} is not a rest day that can be undone.")
    app.state.rests[str(day)] = RestDay(why=r.why, off=True)
    app.tired = None
    return finish(app, f"{day}: back to training as planned")


# ---------- trips ----------

LONGEST_TRIP = 28


def _trip(app, form, replace=None, reset=False):
    """Put a trip in the plan without saving it. replace: the first day of the trip it changes. reset: also re-plan what was moved by hand."""
    old = next((t for t in app.state.trips if t.start == replace), None) if replace else None
    if replace and not old:
        raise Refused("That trip no longer exists.")
    if form.end < form.start:
        raise Refused("The last day must not be before the first.")
    if form.end < app.today:
        raise Refused("That trip is over. What you recorded already counts.")
    if (form.end - form.start).days >= LONGEST_TRIP or form.start > app.today + timedelta(366):
        raise Refused(f"A trip can last up to {LONGEST_TRIP} days and start within a year.")
    if form.start < app.today - timedelta(7) and not old:
        raise Refused("The first day can be at most a week ago.")
    others = [t for t in app.state.trips if t is not old]
    if any(t.start <= form.end and form.start <= t.end for t in others):
        raise Refused("You already have a trip on these dates. Edit that one.")
    begun = old and travel.first_day(old) < app.today
    if begun and form.start != old.start:
        raise Refused("This trip has begun, so its first day stays.")
    first = app.today + timedelta(bool(app.trained))
    passed = {k: d for k, d in old.moved.items() if d < first} if old else {}
    dropped = []
    if old:                                      # what made room on a day that is over stays out
        dropped = [s.key for s in app.chosen(trips=others) if s.key in old.dropped and s.day < first]
    trip = Trip(**form.model_dump(exclude={"zones"}), zones=form.zones if form.flight else 0, moved=passed, dropped=dropped,
                since=old.since if begun else first if form.start < first else None)
    app.state.trips = others
    if reset:
        weeks = {_monday(d) for d in travel.span(travel.first_day(trip), trip.end)}
        for s in app.chosen():
            if s.day >= first and _monday(s.day) in weeks and s.key not in app.state.linked and not s.logged:
                app.state.moves.pop(s.key, None)
    app.state.trips = sorted([*others, app.solve_trip(trip)], key=lambda t: t.start)
    return app.state.trips


def _replan_trips(app, fresh=False):
    """Fit trips into weeks that were just published. fresh: start again, after the plan itself changed."""
    for t in list(app.state.trips):
        if t.end >= app.today:
            new = app.solve_trip(t.model_copy(update={"moved": {}, "dropped": [], "light": [], "easy": [], "solved": []}) if fresh else t)
            app.state.trips = [new if x.start == t.start else x for x in app.state.trips]


def preview_trip(app, form, replace=None, reset=False):
    """What save_trip would do. Changes nothing that is kept."""
    look = lambda: {s.key: (s.day, lib.bare(s.workout.name), s) for s in app.window(app.chosen()) if s.day >= app.today and s.workout.sport != "Rest"}
    short = lambda d: f"{d:%a} {d.day} {d:%b}"
    before = look()
    _trip(app, form, replace, reset)
    after, trip = look(), next(t for t in app.state.trips if t.start == form.start)
    weeks = {_monday(d) for d in travel.span(travel.first_day(trip), trip.end)}
    races = [r for r in planner.read_races(app.events, app.today) if travel.away(trip, r.day) or r.day in travel.eased(trip)]
    both = [(before[k], after[k]) for k in before if k in after]
    return TripPlan(
        moved=[f"{a[1]}: {short(a[0])} to {short(b[0])}" for a, b in both if a[0] != b[0]],
        easier=[f"{short(b[0])}: {a[1]}" + (f" becomes {b[1]}" if a[1] != b[1] else ", lighter") for a, b in both
                if a[2].workout.description != b[2].workout.description and not app.trip_notes.get(b[2].key, "Moved").startswith("Moved")],
        left_out=[f"{a[1]}, {short(a[0])}" for k, a in before.items() if k not in after],
        kept=[f"{b[1]}, {short(b[0])}" for b in after.values() if b[2].key in app.fixed and travel.away(trip, b[0])],
        mine=[f"{b[1]}, {short(b[0])}" for k, b in after.items() if k in app.state.moves and k not in app.state.linked and _monday(b[0]) in weeks],
        races=[f"{r.name}, {short(r.day)}" for r in races], later=trip.end > app.until)


def save_trip(app, form, replace=None, reset=False):
    _trip(app, form, replace, reset)
    later = " Weeks that are not planned yet follow when you generate them." if form.end > app.until else ""
    return finish(app, f"Trip saved: {form.start} to {form.end}.{later}")


def cancel_trip(app, start):
    """Put back what is still ahead. What was done earlier because of the trip stays where it was done."""
    start = parse_day(start, app.today)
    trip = next((t for t in app.state.trips if t.start == start), None)
    if not trip:
        raise Refused("That trip no longer exists.")
    first = app.today + timedelta(bool(app.trained))
    others = [t for t in app.state.trips if t is not trip]
    passed = {k: d for k, d in trip.moved.items() if d < first}
    if travel.first_day(trip) < app.today:       # the days already spent away remain a trip
        app.state.trips = sorted([*others, trip.model_copy(update={"end": app.today - timedelta(1), "moved": passed, "flight": None, "zones": 0, "light": [], "easy": []})],
                                 key=lambda t: t.start)
    else:
        app.state.trips = others
        app.state.moves |= passed
    return finish(app, "Trip cancelled. Sessions that are still ahead are back.")


def adjusted(app):
    """The athlete feels at home in the new time zone: no more easy days because of the phone's move."""
    shifts = [s.model_copy(update={"days": max(0, min(s.days, (app.today - s.first).days))}) for s in app.state.shifts]
    if shifts == app.state.shifts:
        raise Refused("No days are being kept easy because of a journey.")
    app.state.shifts = [s for s in shifts if s.days]
    return finish(app, "Training is back as planned.")


def _untune(app, key):
    for d, t in app.state.tuned.items():
        if t.key == key:
            app.state.tuned[d] = t.model_copy(update={"off": True})


def as_planned(app, day="today"):
    """Take back the harder version of a session."""
    day = parse_day(day, app.today)
    t = app.state.tuned.get(str(day))
    if day < app.today or not t or not t.key or t.off:
        raise Refused(f"Nothing was made harder on {day}.")
    _untune(app, t.key)
    return finish(app, f"{day}: back to the plan")


def check_plan(app):
    """After a sync: rest or ease off if there are signs of fatigue, do more if you are recovered."""
    if not app.state.settings.signed_up:
        raise Refused("There is no plan yet.")
    old = str(app.today - timedelta(60))
    app.state.tuned = {d: t for d, t in app.state.tuned.items() if d > old}
    said = app.step_up(MINE)
    out = finish(app, "")
    eased = [n for n in out.notes if app.tired and n.endswith(app.tired)]
    if app.new_rest:
        r = app.state.rests[str(app.new_rest)]
        said = f"{app.new_rest:%A} is now a full rest day: {r.why}. {r.about}".strip()
    elif eased:
        said = "Made easier. " + " ".join(f"{n}." for n in eased)
    elif app.rest_note:
        said = app.rest_note + "."
    if shift := next((travel.about(x) for x in app.state.shifts if app.today < x.first + timedelta(x.days)), None):
        said = f"{shift} {said}"
    if out.problems:
        said += " The calendar has a problem: " + "; ".join(out.problems)
    note_check(app.state, app.cfg, said)
    app.save()
    return out.model_copy(update={"message": said})


def note_check(state, cfg, text):
    state.checked = Checked(at=f"{datetime.now(ZoneInfo(cfg.athlete.timezone)):%Y-%m-%d %H:%M}", text=text)


def location(app, place, message=None):
    """place: a name to look up, or a Place."""
    try:
        app.state.location = weather.geocode(place) if isinstance(place, str) else place
    except ValueError as e:
        raise Refused(str(e))
    app.save()
    return finish(App(app.athlete), (message + ". " if message else "") + f"Weather now follows {app.state.location.name}")


DAY_OF = {"quality": "Key run or ride", "easy": "Easy run", "extra_easy": "Second easy run, from week 7", "long": "Long run", "ride": "Short ride",
          "ride_long": "Long ride", "push": "Gym: push", "pull": "Gym: pull", "legs": "Gym: legs", "rest": "Full rest"}


GOALS = {"fitness": "General fitness", "5k": "5 km race", "10k": "10 km race", "half": "Half marathon", "marathon": "Marathon", "ride": "Cycling event"}
AVOID = {"runs": "All running", "fast-runs": "Fast running", "heavy-legs": "Heavy squats and deadlifts"}


def settings(app, form):
    """Save the sign-up form (a SignUp) and rebuild the plan from it."""
    s, first_time, city = app.state.settings, not app.state.settings.signed_up, form.city.strip() if isinstance(form.city, str) else form.city
    if first_time and (not city or form.goal is None or form.run_hours is None or form.ride_hours is None):
        raise Refused("Fill in your city, your goal and how much you run and ride now.")
    goal = form.goal or s.goal
    run, ride = (old if new is None else new for old, new in ((s.run_hours, form.run_hours), (s.ride_hours, form.ride_hours)))
    if run == 0 and ride == 0:
        raise Refused("Plan at least one of running and riding: give it some hours, even 0.5.")
    if form.race_day and not app.today < form.race_day <= app.today + timedelta(366):
        raise Refused("The race day must be within the next year.")
    if form.race_day and goal in planner.RACES and (ride if planner.RACES[goal].sport == "Ride" else run) == 0:
        raise Refused("Your goal needs a sport you gave 0 hours.")
    used = {"quality", "long", "easy", "ride", "ride_long", *form.gym} if run else {"quality", "ride", "long", *form.gym}
    if any(getattr(form.days, k) == form.days.rest for k in used - ({"ride", "ride_long"} if ride == 0 else set())):
        raise Refused("The rest day is a full day off. Give it a weekday of its own.")
    before = set() if first_time else set(planner.check(app.base()))
    new = {"days": form.days, "gym": [x for x in GYM if x in form.gym], "start_weekly_hours": form.start_hours, "max_weekly_hours": form.max_hours,
           "avoid": form.avoid, "injuries": form.injuries.strip(), "signed_up": True,
           "goal": goal, "race_day": form.race_day if goal != "fitness" else None, "run_hours": run, "ride_hours": ride,
           "lifts": {**s.lifts, **{ex: round(strength.e1rm(x.weight, x.reps)) for ex, x in form.lifts.items()}}}
    app.state.settings = s.model_copy(update=new)
    app.cfg = athlete_config(app.state.settings)
    app.read_lifts()
    app.plan_season()
    if problems := [p for p in planner.check(app.base()) if p not in before and p[:10] >= str(app.today)]:
        raise Refused("Not saved. These days do not fit together: " + "; ".join(sorted({p.split(": ", 1)[-1] for p in problems})))
    _replan_trips(app, fresh=True)
    return location(app, city, "Settings saved") if city else finish(app, "Settings saved")


def review(app):
    """What happened this week against the plan, as lines of text."""
    done = sum(v for d, v in app.actual.items() if _monday(d) == app.monday)
    lines = [f"This week so far: load {done:.0f}"]
    so_far = app.summary.get(app.monday)
    for c in so_far and so_far.byCategory or []:
        if c.count and not c.training_load:
            lines.append(f"{c.count} {c.category} recorded without any load. If it was hard, log it by hand.")
    sessions = app.chosen()
    for s in sessions:
        w = s.workout
        if app.monday <= s.day < app.today and w.load and not app.actual.get(s.day):
            lines.append(f"Missed {s.day:%a} {w.name}")
            hard = [x.day for x in sessions if x.workout.hard and x.day >= app.today]
            free = [app.today + timedelta(n) for n in range(7 - app.today.weekday())
                    if all(abs((app.today + timedelta(n) - h).days) > 1 for h in hard)]
            if w.hard and free:
                lines.append(f"It still fits on {free[0]:%a %d %b}: move it there if you want it.")
    return lines


def refresh(app):
    lines = review(app)
    if app.until - app.today < timedelta(4):
        lines.append(f"Published until {app.until}. Generate the following week.")
    return push(app, app.state.approved, "\n".join(lines))


def next_week(app):
    lines, target = review(app), app.monday + timedelta(13)
    if app.until >= target:
        lines.append(f"Already generated through {app.until}. Refreshed it with the latest data.")
    else:
        app.until = target
        app.state.until = target
        _replan_trips(app)
        app.save()
        lines.append(f"Generated through Sunday {target}")
    return push(app, app.state.approved, "\n".join(lines))


def start_over(app):
    """Delete every upcoming workout this planner made and generate the current week again.

    Logs of what happened (gym, sport, illness), completed workouts and the annual plan stay.
    """
    gone = [e for e in app.events if (e.external_id or "").startswith(sync.PREFIX)
            and e.day >= app.today and not e.paired_activity_id]
    app.until = app.monday + timedelta(6)
    app.state.until, app.state.choices, app.state.tests, app.state.rests = app.until, {}, [], {}
    app.state.moves = {k: v for k, v in app.state.moves.items() if k in app.state.linked}       # these hold results
    app.state.added = [x for x in app.state.added if x.auto]
    kept = {e.external_id for e in app.events if e.external_id} - {e.external_id for e in gone}
    for e in gone:
        app.client.delete_event(e.id)
        app.events.remove(e)
        app.state.pushed.pop(e.external_id, None)
        app.save()
    # Forget workouts deleted by hand too, so they come back.
    app.state.pushed = {k: v for k, v in app.state.pushed.items() if k in kept}
    _replan_trips(app, fresh=True)
    return finish(app, f"Deleted {len(gone)} planned workouts and generated this week again, through {app.until}")


def upload(app):
    """The first upload approves the schedule; from then on every action writes at once."""
    if not app.state.settings.signed_up:
        raise Refused("Fill in the form on the Settings tab first, so the plan fits you.")
    out = push(app, True, "Uploaded")
    if not out.problems:
        app.state.approved = True
        app.save()
    return out


def recorded(a):
    """One completed activity for showing. Activities that came from Strava are empty in the API."""
    metres, seconds, run = a.distance or 0, a.moving_time or 0, "Run" in (a.type or "")
    pace = seconds / 60 / (metres / 1609.34) if run and metres > 100 else None
    return Activity(id=str(a.id), day=a.start_date_local[:10], at=a.start_date_local[11:16],
                    name=a.name or f"Activity from {(a.source or 'elsewhere').title()}, no details available", sport=a.type or "",
                    minutes=round(seconds / 60), miles=round(metres / 1609.34, 2), load=a.icu_training_load,
                    pace=f"{int(pace + 1 / 120)}:{round(pace * 60) % 60:02}" if pace else None, hr=a.average_heartrate,
                    watts=a.icu_average_watts, event=a.paired_event_id)


def calendar(client, first, last):
    """What the Intervals.icu calendar holds, planned and done, straight from the account."""
    first, last = parse_day(first, D("2000-01-01")), parse_day(last, D("2000-01-01"))
    if not 0 <= (last - first).days <= 62:
        raise Refused("Ask for at most two months.")
    done = [recorded(a) for a in client.activities(first, last)]
    matched = {a.event for a in done}
    planned = [PlannedEvent(id=e.id, day=e.day, name=e.name or e.category.replace("_", " ").capitalize(), sport=e.type or "", category=e.category,
                            minutes=round((e.moving_time or 0) / 60), miles=round((e.distance or 0) / 1609.34, 1), load=e.icu_training_load,
                            description=e.description or "", done=e.id in matched or bool(e.paired_activity_id))
               for e in client.events(first, last) if e.category not in ("TARGET", "PLAN") and not e.for_week]
    return CalendarView(planned=planned, done=sorted(done, key=lambda a: (a.day, a.at)))


def view(app):
    """The whole screen."""
    sessions, notes = app.current()
    now = next((x for x in reversed(app.wellness) if x.id < app.today and x.ctl is not None), Wellness(id=app.today))   # today's row counts planned load
    stage, s, plan = app.season.stage(app.today), app.state.settings, app.cfg.plan
    events = {e.id: e for e in app.events}
    counted = {g.id: g.load for g in app.gym}
    done = [a.model_copy(update={"load": counted.get(a.id, a.load)}) for a in map(recorded, app.activities)]
    finished = {events[a.event].external_id: (a, events[a.event]) for a in done if a.event in events}

    loose = [a for a in done if a.event not in events]

    def recording(s, here):
        """The watch's recording of a gym session that Intervals.icu did not pair. One that came through Strava hides its sport, so it
        only counts when results were logged and nothing else that day can explain it."""
        that_day = [a for a in loose if a.day == s.day]
        gym = [a for a in that_day if a.sport == "WeightTraining"]
        hidden = [a for a in that_day if not a.sport]
        open_ = [x for x in here if x.workout.sport in ("Run", "Ride") and x.key not in finished]
        return gym[0] if gym else hidden[0] if s.logged and len(hidden) == 1 and not open_ else None

    def card(s):
        w = s.workout
        a, e = finished.get(s.key, (None, None))
        if not a and w.sport == "WeightTraining":
            a = recording(s, [x for x in sessions if x.day == s.day])
        return Card(done=a, key=s.key, day=s.day, slot=s.slot, name=e and e.name or w.name, sport=w.sport, kind=w.kind, minutes=w.minutes,
                    miles=round(w.km / 1.609, 1), load=recovery.usual_gym(app.gym, w.kind[4:]) if w.kind.startswith("gym_") else w.load, hard=w.hard, indoor=w.indoor, chosen=s.chosen or s.key in app.state.moves,
                    logged=s.logged, description=e and e.description or w.description,
                    test=None if a or s.day < app.today else "added" if s.key in app.state.tests and w.tested else "can" if lib.can_test(w) else None,
                    trip=app.trip_notes.get(s.key) if not a else None,
                    harder=t.why if not a and s.day >= app.today and (t := app.state.tuned.get(str(s.day))) and t.key == s.key and not t.off and w.description.find("Harder than planned") >= 0 else None)

    conditions = []
    for n in range(7):
        day = app.today + timedelta(n)
        hours = [h for t, h in app.weather.get(day, {}).items() if 8 <= t <= 17]
        if hours:
            run, ride = (weather.decide(k, 60, day, app.weather, app.cfg, app.now) for k in ("Run", "Ride"))
            conditions.append(DayWeather(day=day, low=round(min(h.temp for h in hours)), high=round(max(h.temp for h in hours)),
                                         rain=max(h.prob for h in hours), run=run[1], ride=ride[1]))
    cards = [card(s) for s in app.window(sessions)]
    shown = {c.done.id for c in cards if c.done}
    night, slept = health.latest(app.state.health, app.today)
    return View(
        today=app.today, until=app.until, approved=app.state.approved, place=app.place.name, rests={D(k): r for k, r in app.state.rests.items() if not r.off},
        trips=app.state.trips, phone=app.state.phone,
        eased=travel.shifted(app.state.shifts) | {d: why for t in app.state.trips for d, why in travel.eased(t).items()},
        shift=next((travel.about(x) for x in app.state.shifts if app.today < x.first + timedelta(x.days)), None),
        feel=app.state.feel.get(str(app.today)), evening_day=(tonight := evening_day(app)), evening=app.state.evening.get(str(tonight)), feel_about=app.feel_about, signals=app.signals, checked=app.state.checked, dash=app.dashboard(sessions), health_day=night, health=slept, health_at=app.state.health_at, syncs=app.state.syncs, health_key=bool(app.state.health_key), health_problems=app.state.health_problems, forecast=app.forecast(sessions),
        fitness=now.ctl, fatigue=now.atl, form=now.ctl - now.atl if now.ctl is not None and now.atl is not None else None,
        vo2max=next((x.vo2max for x in reversed(app.wellness) if x.vo2max), None),
        actual=app.actual, weather=conditions, sessions=cards, unplanned=[a for a in done if a.id not in shown], notes=notes,
        stage=stage, stage_about=strength.STAGES[stage].purpose,
        impromptu=app.state.impromptu, sick=app.state.sick, lift_log=app.state.lifts,
        lifts={ex: LiftView(label=strength.label_of(ex), group=strength.GROUP[ex], next=strength.line(ex, stage, app.book, app.today + timedelta(1))) for ex in EXERCISES},
        options=[Option(id=k, about=about) for k, (about, _) in lib.POOL.items() if app.can_run or k not in RUNS],
        source=app.season.source, races=planner.explain(app.season, app.today), can_run=app.can_run, signed_up=s.signed_up,
        settings=SettingsView(days=app.cfg.days, gym=app.cfg.gym, start_hours=plan.start_weekly_hours, max_hours=plan.max_weekly_hours,
                              goal=s.goal, race_day=s.race_day, run_hours=s.run_hours, ride_hours=s.ride_hours, avoid=app.cfg.avoid,
                              injuries=s.injuries, lifts=app.book.known, city=app.state.location and app.state.location.name))


def gym_form(app, day, session, extra=()):
    """What to fill in for a gym session: the prescription as of that day, plus anything already logged or asked for in `extra`."""
    day = parse_day(day, app.today)
    stage, usual = app.season.stage(day), strength.exercises(session, day)
    done = {x.exercise: x for x in app.state.lifts if x.date == day}
    if unknown := set(extra) - set(EXERCISES):
        raise Refused(f"No exercise called {', '.join(sorted(unknown))}.")
    return [GymLine(exercise=ex, label=strength.label_of(ex), group=strength.GROUP[ex], text=strength.line(ex, stage, app.book, day),
                    logged=done.get(ex), last=next(iter(app.book.before(ex, day)[-1:]), None), goal=strength.goal(ex, stage, app.book, day),
                    planned=ex in usual)
            for ex in dict.fromkeys((*usual, *done, *extra))]


def weeks(app):
    miles, hours = (lambda km: round(km / 1.609, 1)), (lambda minutes: round(minutes / 60, 1))
    return [SeasonWeek(week=r.week.start, phase=r.week.phase, recovery=r.week.recovery, target=r.week.target, planned=r.run_load + r.ride_load,
                       run_miles=miles(r.run_km), long_miles=miles(r.long_km), run_h=hours(r.run_min), ride_h=hours(r.ride_min),
                       gym_h=hours(r.strength_min), mobility_h=hours(r.mobility_min), total_h=hours(r.total_min))
            for r in planner.weekly_rows(app.season.targets, app.base())]
