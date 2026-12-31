"""Builds the current schedule: plan -> safe growth -> your choices -> illness -> adaptation -> weather."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import library as lib
from . import planner, state as st, weather
from .adapt import _monday, adapt, apply_sickness, cap_growth, spacing
from .client import Intervals
from .config import athlete_config, athlete_today, credentials, default_athlete
from .models import FatigueTest, Session, SportSettings
from .strength import LiftBook, results
from .sync import RESULTS


def venue(w, indoor, why, speed):
    w.indoor = indoor
    w.name += " (indoor)" if indoor else " (outdoor)"
    if indoor and w.sport == "Run":
        mph = speed * 2.23694
        why += (f"\nTreadmill at 1% incline. Speed = pace % x {mph:.1f} mph, "
                f"so easy is {mph * .76:.1f}-{mph * .83:.1f} mph.")
    w.description = f"{why}\n{w.description}"


def fatigue_tests(settings):
    """{sport: FatigueTest} for the sports where Intervals.icu looks for one, with exactly the target it looks for."""
    out = {}
    for sport, kind in (("Run", "PACE"), ("Ride", "POWER")):
        s = next((s for s in settings if sport in s.types), None)
        now, fixed = (s.threshold_pace, s.sft_threshold_pace) if s and sport == "Run" else (s.ftp, s.sft_ftp) if s else (None, None)
        if not s or s.sft_type != kind or not now:
            continue
        target = (fixed or now) * (s.sft_target_percent or 105) / 100
        pace = round(lib.MILE / target) if sport == "Run" else 0
        out[sport] = FatigueTest(percent=round(target / now * 100), seconds=s.sft_duration or 180,
                                 label=f"{pace // 60}:{pace % 60:02} per mile" if pace else f"{target:.0f} W")
    return out


def completed_load(client, first, last):
    """{day: load actually recorded}.

    Wellness `ctlLoad` is not usable for this: for today it also counts planned workouts.
    """
    days = [first + timedelta(n) for n in range((last - first).days + 1)]
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(lambda d: client.summary(d, d), days))
    return {d: sum(w.training_load or 0 for w in r) for d, r in zip(days, rows)}


class App:
    def __init__(self, athlete=None):
        self.athlete = athlete or default_athlete()
        self.state = st.load(self.athlete)
        settings = self.state.settings
        self.cfg = athlete_config(settings)
        self.client, self.today = Intervals(*credentials(self.athlete)), athlete_today(self.cfg)
        plan = self.cfg.plan
        self.start = plan.publish_from or self.today
        self.until = self.state.until or _monday(self.today) + timedelta(13)
        self.events = self.client.events(self.start - timedelta(7), max(self.start + timedelta(300), self.today + timedelta(120)))
        self.wellness = self.client.wellness(min(self.start, self.today) - timedelta(40), self.today)
        self.activities = self.client.activities(min(self.start, _monday(self.today)), self.today)
        sports = self.client.sport_settings()
        run = next((s for s in sports if "Run" in s.types), SportSettings(types=[]))
        self.can_run = bool(run.threshold_pace)
        self.speed = lib.Speed(run.threshold_pace or 2.7)       # without a pace no run is ever planned
        zones = run.hr_zones or []
        self.speed.easy_hr = zones[1] if len(zones) > 1 else None
        self.speed.hard_hr = round(0.9 * run.max_hr) if run.max_hr else None
        self.speed.tests = fatigue_tests(sports)
        self.read_lifts()
        self.monday = _monday(self.today)
        self.actual = completed_load(self.client, min(self.monday, self.today - timedelta(3)), self.today)
        self.summary = {w.date: w for w in self.client.summary(self.monday - timedelta(28), self.today)}
        self.history = {m: w.training_load or 0 for m, w in self.summary.items()}
        self.runs, self.rides = ({m: sum(c.training_load or 0 for c in w.byCategory or [] if c.category == kind)
                             for m, w in self.summary.items()} for kind in ("Run", "Ride"))
        self.plan_season()
        place = self.state.location or self.cfg.location.model_copy(update={"tz": self.cfg.athlete.timezone})
        self.place, self.now = place, datetime.now(ZoneInfo(place.tz))
        try:
            self.weather = weather.forecast(place.lat, place.lon, place.tz)
        except Exception as e:       # weather is a refinement; the plan must work without it
            print(f"weather unavailable ({type(e).__name__}); indoor/outdoor left open")
            self.weather = {}

    def save(self):
        st.save(self.athlete, self.state)

    def read_lifts(self):
        self.book = LiftBook(self.state.lifts, self.state.settings.lifts)

    def plan_season(self):
        """Weekly targets, from the calendar or else from recent training. The sign-up answers fill in what was never recorded."""
        s, before = self.state.settings, [self.monday - timedelta(7 * n) for n in range(1, 5)]
        recent = []
        for loads, hours, per_hour in ((self.runs, s.run_hours, 63), (self.rides, s.ride_hours, 46)):
            load = sum(loads.get(m, 0) for m in before) / 4
            if hours == 0:                       # does not want this sport
                load = 0
            elif hours and load < 20:
                for m in before:                 # so the growth limit starts from it too
                    self.history[m] = self.history.get(m, 0) + hours * per_hour - loads.get(m, 0)
                    loads[m] = hours * per_hour
                load = hours * per_hour
            recent.append(load)
        self.speed.goals = planner.goal_speeds(planner.read_races(self.events, self.today))
        self.season = planner.season(self.events, self.cfg, self.speed, self.start, self.today, recent, self.can_run, s.goal, s.race_day)

    def base(self):
        """The plan with this week and next kept within a safe step of recent training."""
        sessions = planner.generate(self.season, self.cfg, self.speed, self.start, self.book)
        history, runs = dict(self.history), dict(self.runs)
        if self.monday in {_monday(s.day) for s in sessions}:
            left = [s for s in sessions if _monday(s.day) == self.monday
                    and (s.day > self.today or s.day == self.today and not self.actual.get(self.today))]
            history[self.monday] = history.get(self.monday, 0) + sum(s.workout.load for s in left)
            runs[self.monday] = runs.get(self.monday, 0) + sum(s.workout.load for s in left if s.workout.sport == "Run")
        self.growth_notes = cap_growth(sessions, history, runs, self.today, self.cfg, self.speed,
                                       self.season.first - timedelta(7))
        return sessions

    def build(self, c, day):
        w = planner.pick(c.pick, day, self.speed, self.book, self.season.stage(day), c.minutes, c.miles)
        if c.indoor is not None and w.sport in ("Run", "Ride"):
            w.indoor = c.indoor
        return w

    def chosen(self, sessions=None):
        """Plan plus your swaps, extra sessions, skips and moves."""
        sessions = self.base() if sessions is None else sessions
        extra = {}
        for a in self.state.added:
            sessions.append(Session(day=a.date, slot=a.slot, workout=lib.rest_day(), chosen=True))
            extra[sessions[-1].key] = a
        for s in sessions:
            if day := self.state.moves.get(s.key):
                s.day = day
            if c := self.state.choices.get(s.key) or extra.get(s.key):
                s.workout, s.chosen = self.build(c, s.day), True
        fast = {s.day - timedelta(1) for s in sessions if s.workout.hard and s.workout.sport == "Run"}
        for s in sessions:                       # no heavy deadlift the day before a hard run
            if s.chosen and s.workout.kind == "gym_pull" and s.day in fast:
                s.workout = lib.strength("pull", self.season.stage(s.day), self.book, s.day, light_legs=True)
        return sorted(sessions, key=lambda s: (s.day, s.slot))

    def current(self):
        base = self.base()
        baseline = defaultdict(float)
        for s in base:
            baseline[_monday(s.day)] += s.workout.load
        first = _monday(self.start)
        baseline[first] += sum(v for d, v in self.actual.items() if first <= d < self.start)
        sessions = self.chosen(base)
        finished = []
        for s in sessions:
            if s.workout.kind.startswith("gym_") and (done := results(self.book, s.day)):
                s.logged = True
                s.workout.description += RESULTS + "\n".join(done)
                finished.append((s, s.workout))
        notes = list(self.growth_notes)
        light = lambda s: lib.strength(s.workout.kind.removeprefix("gym_"), "recovery", self.book, s.day)
        planned = {s.key: s.workout for s in sessions}
        notes += apply_sickness(sessions, self.state.sick, self.today, self.speed, light)
        ill = {s.key for s in sessions if s.workout is not planned[s.key]}
        notes += spacing(sessions, self.today, self.actual, self.speed)   # after illness: a cancelled run needs no room
        sessions, more = adapt(sessions, dict(baseline), self.today, self.actual, self.state.impromptu,
                               self.wellness, self.cfg, self.speed)
        for s in sessions:           # last, so a session that was made easier keeps its test; not while ill
            if s.key in self.state.tests and s.key not in ill and lib.can_test(s.workout):
                s.workout = lib.with_fatigue_test(s.workout, self.speed)
        for s, w in finished:        # a finished session is history, whatever the rules above decided
            s.workout = w
        self.apply_weather(sessions)
        return sessions, notes + more

    def apply_weather(self, sessions):
        for s in sessions:
            w = s.workout
            if w.sport not in ("Run", "Ride") or s.day < self.today:
                continue
            if w.indoor is not None:
                venue(w, w.indoor, "Indoors: your choice" if w.indoor else "Outdoors: your choice", self.speed)
            elif d := weather.decide(w.sport, w.minutes, s.day, self.weather, self.cfg, self.now):
                venue(w, *d, self.speed)

    def window(self, sessions):
        return [s for s in sessions if self.start <= s.day <= self.until]
