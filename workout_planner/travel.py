"""Trips: what happens to training planned for days away, and on the days after a flight.

What matters most moves to a free day of the same week, the rest is left out and never made up. Where sessions go is worked out once, when
the trip is saved or its week is published, and kept, so a refresh does not reshuffle them.

Travel tires with any transport; the consensus statement of Janse van Rensburg et al. (Sports Medicine, 2021) separates trips over 3 hours
from shorter ones, counts jet lag from 3 time zones, and puts adjusting at a day per zone going east and half a day going west. It advises low
to moderate intensity on arrival. No source says how much less to train: the 45 minutes and the 4 days here are this planner's own caution.
"""
from datetime import timedelta
from math import asin, ceil, cos, radians, sin, sqrt

from . import library as lib
from . import planner
from .adapt import _monday
from .models import Shift

LONG_FLIGHT, JET_LAG, MOST_DAYS, SHORT = 3, 3, 4, 45          # hours, time zones, eased days, minutes
FAR = 2000                                                    # km, roughly a 3 hour flight
MOVES = ("Run", "Ride")


def first_day(trip):
    """The first day the trip changes: a trip entered late leaves what has passed alone."""
    return max(trip.start, trip.since or trip.start)


def away(trip, day):
    return first_day(trip) <= day <= trip.end


def span(first, last):
    return {first + timedelta(n) for n in range((last - first).days + 1)}


def lag(zones):
    """Days to adjust after that many time zones; east is positive."""
    return min(MOST_DAYS, ceil(abs(zones) * (1 if zones > 0 else 0.5))) if abs(zones) >= JET_LAG else 0


def eased(trip):
    """{day: why}: nothing hard on these days."""
    if not trip.flight:
        return {}
    out = lag(trip.zones)
    back = min(lag(-trip.zones), max(1, (trip.end - trip.start).days))
    long = trip.flight == "long"
    days = {trip.start + timedelta(n): "after your flight" for n in range(1, max(out, long) + 1) if trip.start + timedelta(n) <= trip.end}
    return days | {trip.end + timedelta(n): "after your flight home" for n in range(1, max(back, long) + 1)}


def distance(a, b):
    """km between two phones, or 0 if either did not say."""
    if None in (a.lat, a.lon, b.lat, b.lon):
        return 0
    la, lo, mb, mo = (radians(x) for x in (a.lat, a.lon, b.lat, b.lon))
    return 12742 * asin(min(1, sqrt(sin((mb - la) / 2) ** 2 + cos(la) * cos(mb) * sin((mo - lo) / 2) ** 2)))


def zones(before, now):
    """Hours from one clock to another, the short way round."""
    return ((now - before) / 60 + 12) % 24 - 12


def arrive(old, new, shifts):
    """The easy days, now that the phone is at `new`. Only a move counts: what the clock was when it was first seen is the normal one."""
    last = shifts[-1] if shifts else None
    running = last if last and new.day < last.first + timedelta(last.days) else None
    first = new.day + timedelta(old.day == new.day)                   # seen in both places today: this is the travel day
    if abs(zones(old.offset, new.offset)) >= JET_LAG or running and abs(zones(old.offset, new.offset)) > 1:
        base = running.home if running and running.zones else old.offset                     # a stop on the way: the body is still at home
        change = zones(base, new.offset)
        days = lag(change)
        if not days and running:                                      # back before the body got used to it
            change = zones(old.offset, new.offset)
            days = min(lag(change) or 1, max(1, (new.day - running.first).days))
        if days:
            kept = [s if s is not running else s.model_copy(update={"days": max(0, (first - s.first).days)}) for s in shifts]
            return [*[s for s in kept if s.days > 0], Shift(first=first, days=days, zones=change, home=base)]
    elif not running and old.placed and distance(old, new) >= FAR:
        return [*shifts, Shift(first=new.day + timedelta(old.placed == new.day), days=1, zones=0, home=new.offset)]
    return shifts


def about(shift):
    """What the phone's move means."""
    far = f"{abs(shift.zones):g} time zones {'east' if shift.zones > 0 else 'west'}" if shift.zones else "a long way"
    last = shift.first + timedelta(shift.days - 1)
    return f"Your phone moved {far}. Nothing hard until {last:%A} {last.day} {last:%B}, while your body catches up."


def shifted(shifts):
    return {s.first + timedelta(n): "while you get over the journey" for s in shifts for n in range(s.days)}


def rank(w):
    """What to save first; None for a session that only fills the week."""
    if w.sport == "Run":
        return 0 if w.kind == "long_run" else 1 if w.hard else None
    if w.sport == "Ride":
        return 2 if w.hard else 3 if w.minutes >= 60 else None
    return {"gym_legs": 4, "gym_pull": 5, "gym_push": 6}.get(w.kind)


def stays(trip, s):
    """Does it stay where it is during the trip?"""
    w = s.workout
    return w.sport == "Run" and trip.run or w.sport in ("WeightTraining", "Workout") and trip.gym


def travelling(trip, day):
    return day in (trip.start, trip.end)


def at(s, day, **workout):
    return s.model_copy(update={"day": day, "workout": s.workout.model_copy(update=workout)})


class Week:
    """One week being rearranged around a trip."""

    def __init__(self, live, fixed, days, closed_to_gym, tired, races):
        self.live, self.fixed, self.days, self.closed_to_gym, self.tired, self.races = live, fixed, days, closed_to_gym, tired, races
        self.before = set(planner.check(live))
        self.moved, self.dropped, self.light, self.easy = {}, [], set(), set()

    def place(self, live, s, day):
        """(sessions, left out, made lighter) with s on that day, or None if it does not fit."""
        w, others = s.workout, [x for x in live if x.key != s.key]
        here, out = [x for x in others if x.day == day], []
        if w.sport in MOVES:
            out = [x for x in here if x.workout.sport in MOVES]
            if any(x.key in self.fixed or x.key in self.moved or rank(x.workout) is not None for x in out):
                return None
        elif day in self.closed_to_gym or any(x.workout.sport == "WeightTraining" or x.workout.kind == "long_run" for x in here):
            return None
        if w.hard and (day in self.tired or any(0 <= (r - day).days <= 3 for r in self.races)):
            return None
        if w.kind == "long_run" and any(x.workout.kind == "long_run" and abs((x.day - day).days) < 4 for x in others):
            return None
        new = [x for x in others if x not in out] + [at(s, day)]
        runs = {x.day for x in new if x.workout.hard and x.workout.sport == "Run"}
        heavy = [x for x in new if x.workout.sport == "WeightTraining" and x.workout.leg_stress and x.day + timedelta(1) in runs and x.key not in self.fixed]
        new = [at(x, x.day, leg_stress=False) if x in heavy else x for x in new]
        hard = {x.day for x in new if x.workout.hard}
        row = any({day + timedelta(n + k) for k in range(3)} <= hard for n in (-2, -1, 0))
        if set(planner.check(new)) - self.before or w.hard and row:
            return None
        return new, out, {x.key for x in heavy}

    def fit(self, s):
        """Put s on the nearest day that works. If only a hard session next to it is in the way, that one makes room."""
        for day in self.days:
            if got := self.place(self.live, s, day):
                return self.take(s, day, got)
            near = [x for x in self.live if x.key not in self.fixed and x.key not in self.moved and x.workout.hard and abs((x.day - day).days) <= 1
                    and rank(x.workout) > rank(s.workout)]
            for x in near:
                rest = [y for y in self.live if y.key != x.key]
                for other in self.days:
                    if other != day and (first := self.place(rest, s, day)) and (got := self.place(first[0], x, other)):
                        self.take(x, other, got)
                        return self.take(s, day, (got[0], first[1], first[2]))
                if x.workout.sport == "Ride" and x.day != day and (got := self.place([*rest, at(x, x.day, hard=False)], s, day)):
                    self.easy.add(x.key)
                    return self.take(s, day, got)
        return False

    def take(self, s, day, got):
        self.live, out, light = got
        self.moved[s.key] = day
        self.dropped += out
        self.light |= light
        return True


def solve(trip, sessions, fixed, first, until, rest, closed=(), tired=(), races=()):
    """The trip with a place for what it displaces, one published week at a time.

    sessions: the plan without this trip. fixed: keys the athlete decided about. first: the first day that may still change.
    closed: days nothing may move to. tired: eased days of other trips."""
    fixed = set(fixed) | {s.key for s in sessions if s.day < first}
    moved, dropped, light, easy, solved = dict(trip.moved), list(trip.dropped), set(trip.light), set(trip.easy), list(trip.solved)
    window, soft = span(first_day(trip), trip.end), {*tired, *eased(trip)}
    monday = _monday(first_day(trip))
    while monday <= min(trip.end, until):
        days = [d for d in sorted(span(monday, monday + timedelta(6))) if first <= d <= until and d not in window and d not in closed]
        if trip.run or trip.gym or not any(monday <= d <= monday + timedelta(6) and d >= first for d in window):
            days = [d for d in days if d.weekday() != rest]          # without an empty day away, the rest day is still needed
        ahead = [d for d in days if d < first_day(trip)]
        order = ahead[::-1] + [d for d in days if d > trip.end]
        if monday not in solved:
            near = [at(s, moved.get(s.key, s.day)) for s in sessions if s.workout.sport != "Rest" and s.key not in dropped
                    and monday - timedelta(4) <= s.day <= monday + timedelta(10)]
            inside = [s for s in near if s.day in window and s.day >= first and monday <= s.day <= monday + timedelta(6) and s.key not in fixed]
            move = [s for s in inside if rank(s.workout) is not None and not (stays(trip, s) and (s.workout.sport != "Run" or not travelling(trip, s.day)))]
            live = [s for s in near if s not in inside or stays(trip, s) and s not in move]
            week = Week(live, fixed, order, {d for d in order if d.weekday() == rest}, soft, races)
            for s in sorted(move, key=lambda s: rank(s.workout)):
                if not week.fit(s) and stays(trip, s):
                    week.live.append(at(s, s.day, hard=False))
            taken = {s.day for s in week.live if s.workout.sport == "Run"}
            for x in week.dropped:                                    # a run that made room can be done there instead
                free = [d for d in sorted(window, reverse=True) if d >= first and monday <= d <= monday + timedelta(6) and d not in taken]
                if trip.run and x.workout.sport == "Run" and free:
                    week.moved[x.key] = free[0]
                    taken.add(free[0])
                else:
                    dropped.append(x.key)
            moved, light, easy, solved = moved | week.moved, light | week.light, easy | week.easy, [*solved, monday]
        monday += timedelta(7)
    return trip.model_copy(update={"moved": moved, "dropped": dropped, "light": sorted(light), "easy": sorted(easy), "solved": solved})


def easy(w, speed):
    """An easy run or ride in its place, short and never more load than it had."""
    make = (lambda m: lib.easy_run(speed, m)) if w.sport == "Run" else lib.ride
    return next((x for m in range(SHORT, 20, -5) if (x := make(min(m, w.minutes))).load <= w.load), make(20))


def gentle(s, speed, light_gym):
    """The session without anything hard, or None if it has nothing hard."""
    w = s.workout
    if w.sport == "WeightTraining":
        return light_gym(s) if w.leg_stress else None
    if not w.hard:
        return None
    return easy(w, speed)


def apply(sessions, trips, fixed, speed, light_gym, shifts=()):
    """(sessions, {key: what the trip did to it}) with every trip in place. What the athlete picked or moved stays as it is."""
    notes, soft = {}, shifted(shifts) | {d: why for t in trips for d, why in eased(t).items()}
    for trip in trips:
        out = []
        for s in sessions:
            if s.key in trip.dropped and s.key not in fixed:
                continue
            if day := trip.moved.get(s.key):
                s.day, notes[s.key] = day, "Moved for your trip"
            inside, w = away(trip, s.day), s.workout
            if inside and w.sport == "Rest":
                continue
            if s.key in fixed:
                out.append(s)
                continue
            new = None
            if inside:
                if not stays(trip, s):
                    continue
                if w.sport == "WeightTraining":
                    new = light_gym(s)
                elif w.sport == "Run" and travelling(trip, s.day) and (w.hard or w.minutes > SHORT):
                    new = easy(w, speed)
                why = "Kept light for your trip"
            if not new and s.key in {*trip.light, *trip.easy}:
                new, why = gentle(s, speed, light_gym), "Easier to make room for your trip"
            if new:
                s.workout, notes[s.key] = new, why
            out.append(s)
        length = (trip.end - first_day(trip)).days + 1
        if length >= 7 and not trip.run:                              # a week or more without running: start again with an easy one
            back = [s for s in out if s.workout.sport == "Run" and trip.end < s.day <= trip.end + timedelta(7)]
            back = min(back, key=lambda s: s.day, default=None)
            if back and back.key not in fixed and (new := gentle(back, speed, light_gym)):
                back.workout, notes[back.key] = new, "Easier, your first run in a while"
        sessions = out
    for s in sessions:
        if s.day in soft and s.key not in fixed and not notes.get(s.key, "").startswith("Kept") and (new := gentle(s, speed, light_gym)):
            s.workout, notes[s.key] = new, f"Easier {soft[s.day]}"
    return sessions, notes


def release(trips, key):
    """The athlete now decides about this session."""
    return [t.model_copy(update={"moved": {k: d for k, d in t.moved.items() if k != key}, "dropped": [k for k in t.dropped if k != key]}) for t in trips]
