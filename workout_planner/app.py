"""Builds the current schedule: plan -> safe growth -> your choices -> illness -> adaptation -> weather."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import library as lib
from . import dashboard, health, planner, progress, recovery, state as st, travel, weather
from .adapt import _monday, adapt, apply_sickness, cap_growth, spacing
from .client import Intervals
from .config import athlete_config, athlete_today, credentials, default_athlete
from .models import FatigueTest, Session, SportSettings, Tuned
from .strength import LiftBook, results
from .sync import PREFIX, RESULTS, fingerprint


D = date.fromisoformat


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


_long = {}                                      # {athlete: (what it was read for, curves, wellness)}


def long_view(client, athlete, today, recent):
    """A year of thresholds. Read again each day and after each new activity. Progress is an extra, so the page works without it."""
    mark = today, max((str(a.id) for a in recent), default=None), len(recent)
    if athlete not in _long or _long[athlete][0] != mark:
        try:
            _long[athlete] = mark, client.pace_curves(progress.threshold_windows(today)), client.wellness(today - timedelta(370), today)
        except Exception as e:
            print(f"no long-term progress ({type(e).__name__}: {e})")
            return _long[athlete][1:] if athlete in _long else ([], [])
    return _long[athlete][1:]


def adopt(state, events, today, until):
    """Take over the days of sessions the athlete dragged elsewhere on the Intervals.icu calendar."""
    for e in events:
        key, made = e.external_id or "", state.pushed.get(e.external_id or "")
        if not key.startswith(PREFIX) or not made or e.paired_activity_id or str(e.day) == made.stored.day or not today <= e.day <= until:
            continue
        recovery.release(state.rests, key)
        state.trips = travel.release(state.trips, key)
        state.linked.pop(key, None)
        state.moves[key] = e.day
        if fingerprint(e).model_copy(update={"day": made.stored.day}) == made.stored:      # nothing else was edited, so it stays ours to update
            state.pushed[key] = made.model_copy(update={"stored": fingerprint(e)})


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
        adopt(self.state, self.events, self.today, self.until)
        self.wellness = health.fill(self.client.wellness(self.today - timedelta(125), self.today), self.state.health)
        recent = self.client.activities(min(self.start, self.today - timedelta(42)), self.today)
        first = min(self.start, _monday(self.today), self.today - timedelta(1))
        self.activities = [a for a in recent if a.start_date_local[:10] >= str(first)]
        self.recent = recent
        self.gym = recovery.gym_loads(recent, [x for x in self.state.lifts if x.date >= self.today - timedelta(42)])
        sports = self.client.sport_settings()
        run = next((s for s in sports if "Run" in s.types), SportSettings(types=[]))
        self.can_run = bool(run.threshold_pace)
        self.thresholds = {"Run": run.threshold_pace, "Ride": next((s.ftp for s in sports if "Ride" in s.types), None)}
        self.speed = lib.Speed(run.threshold_pace or 2.7)       # without a pace no run is ever planned
        zones = run.hr_zones or []
        self.speed.easy_hr = zones[1] if len(zones) > 1 else None
        self.speed.hard_hr = round(0.9 * run.max_hr) if run.max_hr else None
        self.speed.tests = fatigue_tests(sports)
        self.read_lifts()
        self.monday = _monday(self.today)
        self.actual = completed_load(self.client, min(self.monday, self.today - timedelta(3)), self.today)
        self.past_weeks = {w.date: w for w in self.client.summary(self.monday - timedelta(49), self.today)}
        self.summary = {m: w for m, w in self.past_weeks.items() if m >= self.monday - timedelta(28)}
        self.history = {m: w.training_load or 0 for m, w in self.summary.items()}
        self.runs, self.rides = ({m: sum(c.training_load or 0 for c in w.byCategory or [] if c.category == kind)
                             for m, w in self.summary.items()} for kind in ("Run", "Ride"))
        self.plan_season()
        place = self.state.location or self.cfg.location.model_copy(update={"tz": self.cfg.athlete.timezone})
        self.place, self.now = place, datetime.now(ZoneInfo(place.tz))
        self.decide_rest()
        try:
            self.weather = weather.forecast(place.lat, place.lon, place.tz)
        except Exception as e:       # weather is a refinement; the plan must work without it
            print(f"weather unavailable ({type(e).__name__}); indoor/outdoor left open")
            self.weather = {}

    def decide_rest(self):
        """Make today a full rest day if it is due, or tomorrow once today's training is done. A decision stays until you change it."""
        self.signals, self.tired, self.rest_note, self.new_rest, state, today = [], None, None, None, self.state, self.today
        self.ready, _ = dashboard.recovery_score(today, *dashboard.readings(self.wellness, state.health))
        active = lambda d: bool(self.actual.get(d) or any(a.start_date_local[:10] == str(d) for a in self.activities)
                                or any(x.date == d for x in (*state.lifts, *state.impromptu)))
        self.trained = trained = active(today)
        yesterday, morning, night = today - timedelta(1), state.feel.get(str(today)), state.evening.get(str(today))
        self.over = over = trained or bool(night)            # the next day to decide about is tomorrow
        last = None if morning or night else state.evening.get(str(yesterday))       # counts until this morning's check-in
        if last:
            sign, self.feel_about = recovery.felt(last, state.feel.get(str(yesterday)), active(yesterday), True, " last night")
        elif night:
            sign, self.feel_about = recovery.felt(night, morning, trained, True, " tonight")
        else:
            sign, self.feel_about = recovery.felt(morning)
        if any(not x.end or x.end >= today for x in state.sick):
            return
        efforts = [a.icu_rpe for a in self.activities if a.icu_rpe and a.start_date_local[:10] in (str(today), str(yesterday))]
        efforts += [x.rpe for x in state.impromptu if x.date in (today, yesterday)]
        found = recovery.signals(self.wellness, today, self.cfg.guardrails, sign, efforts, self.actual.get(today, 0) if over else None,
                                 recovery.unseen(self.gym, state.impromptu), recovery.steady(self.gym, len(self.cfg.gym)), self.ready)
        self.signals = [s.text for s in found if s.points > 0]
        day, points = today + timedelta(over), recovery.score(found)
        if str(day) in state.rests or day > self.until:
            return
        if points >= 2:
            sessions = self.chosen()
            here = [s for s in sessions if s.day == day and s.workout.sport != "Rest"]
            picked = [s.workout.name for s in here if s.chosen or s.key in state.moves]
            rested = not active(day - timedelta(1)) and not (sign and sign.points >= 2)       # a day off did not help: another one
            spent = (night or morning or last) == "exhausted"
            if here and spent or here and not picked and not rested:
                self.new_rest = day
                return self.rest(day, recovery.why(found), sessions)
            if here and picked and not rested:
                self.rest_note = f"{day}: a full rest day would suit you ({recovery.why(found)}), but you picked {', '.join(picked)}, so it stays"
                return
        if points >= 2 or points > 0 and any(s.alone for s in found):
            self.tired = recovery.why(found)

    def clock(self):
        return datetime.now(ZoneInfo(self.cfg.athlete.timezone))

    def step_up(self, mine):
        """Use a good recovery: take back a rest day that is no longer needed, or else make today's session a notch harder. Returns what
        it did or why not. Only today: tomorrow has its own morning. mine: the reason on rest days the athlete asked for."""
        state, today, g = self.state, self.today, self.cfg.guardrails
        if any(not x.end or (today - x.end).days <= 14 for x in state.sick):
            return "No change: you are ill or just were."
        if self.signals:
            return f"Nothing made harder: {', '.join(self.signals)}."
        if self.ready is None:
            return "No change: there is no recovery score for today yet."
        if self.ready < recovery.RECOVERED:
            return f"No change: recovery is {self.ready}%, and {recovery.RECOVERED}% is needed for more."
        if self.over:
            return f"No change: you are recovered, and today{"'s training is done" if self.trained else ' is over'}."
        if t := state.tuned.get(str(today)):
            return "No change: you want today as planned." if t.off else t.about
        if today in travel.shifted(state.shifts) or any(travel.away(t, today) or today in travel.eased(t) for t in state.trips):
            return "No change: you are recovered, and travel days stay easy."
        why, rest = f"recovery {self.ready}% and no signs of fatigue", state.rests.get(str(today))
        if rest and not rest.off:
            if rest.why == mine:
                return "No change: you asked for a rest day today."
            del state.rests[str(today)]
            state.tuned[str(today)] = Tuned(key=None, why=why, about=f"Today is no longer a rest day: {why}. Its training is back as planned.")
            return state.tuned[str(today)].about
        week = self.season.program.get(self.monday)
        races = planner.read_races(self.events, today - timedelta(7))
        if not week or week.stage in ("recovery", "taper") or week.focus == "race" or any(w.recovery for w in self.season.weeks if w.start == self.monday):
            return "No change: you are recovered, and this is an easy week on purpose."
        if any(-7 <= (r.day - today).days <= 10 for r in races):
            return "No change: you are recovered, and a race is too near for more."
        recent = [t for d, t in state.tuned.items() if t.key and not t.off and str(today - timedelta(7)) < d < str(today)]
        if len(recent) >= g.max_step_ups:
            return f"No change: you are recovered, and {len(recent)} sessions were already made harder in the last 7 days."
        sessions, _ = self.current()
        room = self.room(sessions)
        hard = {s.day for s in sessions if s.workout.hard or s.workout.leg_stress}
        beside = hard & {today - timedelta(1), today + timedelta(1)}
        here = [s for s in sessions if s.day == today and not s.chosen and not s.logged and s.key not in state.tests and s.workout.sport in ("Run", "Ride")]
        why_not = "nothing planned today can be made harder"
        for s in sorted(here, key=lambda s: (not s.workout.hard, s.workout.sport != "Run")):
            old, new = s.workout, lib.harder(s.workout, self.speed)
            steady = old.kind == "endurance_ride" or old.kind == "easy_run" and all(n == 1 for n, _ in old.blocks)
            if not new:
                continue
            if steady and beside:            # easy days next to hard ones are what makes the hard ones work
                why_not = "today is meant to be easy, next to a hard day"
                continue
            if new.load - old.load > min(room["all"], room["run"] if old.sport == "Run" else room["all"]):
                why_not = "this week's load is at its limit"
                continue
            state.tuned[str(today)] = Tuned(key=s.key, why=why, about=f"Today is harder, {lib.bare(old.name)} -> {lib.bare(new.name)}: {why}.")
            return state.tuned[str(today)].about
        return f"No change: you are recovered, but {why_not}."

    def room(self, sessions):
        """Load that still fits into this week, over the plan and over what recent weeks allow."""
        g, before = self.cfg.guardrails, [self.monday - timedelta(7 * n) for n in range(1, 5)]
        left = [s.workout for s in sessions if self.today <= s.day <= self.monday + timedelta(6)]
        target = next((w.target for w in self.season.weeks if w.start == self.monday), 0)
        usual = lambda loads: sum(loads.get(m, 0) for m in before) / 4
        out = {}
        for name, loads, todo, limit in (("all", self.history, left, max(130, target, usual(self.history) * g.max_total_step)),
                                         ("run", self.runs, [w for w in left if w.sport == "Run"], max(70, usual(self.runs) * g.max_run_step))):
            out[name] = limit * g.load_tolerance - loads.get(self.monday, 0) - sum(w.load for w in todo)
        return out

    def forecast(self, sessions):
        """{day: form going into it in % of fitness}, if you do what is planned."""
        now = recovery.fitness(self.wellness, self.today, None, recovery.unseen(self.gym, self.state.impromptu), recovery.steady(self.gym, len(self.cfg.gym)))
        out, day = {}, self.today
        while now and day < self.until:
            load = sum(recovery.usual_gym(self.gym, s.workout.kind[4:]) if s.workout.kind.startswith("gym_") else s.workout.load
                       for s in sessions if s.day == day)
            if day == self.today:
                more = recovery.unseen(self.gym, self.state.impromptu).get(day, 0) + self.actual.get(day, 0)
                load = more or load
            now, day = recovery.step(now, load), day + timedelta(1)
            out[day] = round(recovery.percent(now))
        return out

    def dashboard(self, sessions):
        """Load as Intervals.icu counts it, so the curves match its own; only today's strain counts gym by effort."""
        usual = [g.recorded for g in self.gym if g.id]
        gym = sum(usual) / len(usual) if usual else 0
        planned = lambda day, lifting: sum(lifting(s) if s.workout.kind.startswith("gym_") else s.workout.load for s in sessions if s.day == day)
        days = [self.today + timedelta(n) for n in range(1, (self.until - self.today).days + 1)]
        recorded = self.actual.get(self.today, 0)
        d = dashboard.build(self.today, self.wellness, self.state.health, recorded + recovery.unseen(self.gym, self.state.impromptu).get(self.today, 0), recorded,
                               planned(self.today, lambda s: recovery.usual_gym(self.gym, s.workout.kind[4:])), {d: planned(d, lambda s: gym) for d in days},
                               self.past_weeks, self.season.targets, self.recent)
        vo2 = {r.id: r.vo2max for r in self.wellness if r.vo2max}
        return d.model_copy(update={"dials": dashboard.dials(d, self.today, planned(self.today, lambda s: recovery.usual_gym(self.gym, s.workout.kind[4:])), vo2),
                                    "progress": self.progress()})

    def progress(self):
        curves, year = long_view(self.client, self.athlete, self.today, self.recent)
        return progress.build(self.today, curves, year, self.thresholds, self.state.efforts.values(), planner.read_races(self.events, self.today, self.state.settings.goal, self.state.settings.race_day))

    def rest(self, day, reason, sessions=None):
        races = [r.day for r in planner.read_races(self.events, self.today)]
        self.state.rests[str(day)] = recovery.clear(self.chosen() if sessions is None else sessions, day, reason, self.cfg.days.rest, self.until, races, self.state.trips)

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

    def chosen(self, sessions=None, trips=None):
        """Plan plus your swaps, extra sessions, skips, moves and trips. trips: others than the saved ones."""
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
        sessions = recovery.apply(sessions, self.state.rests)
        self.fixed = {s.key for s in sessions if s.chosen or s.key in self.state.moves}
        sessions, self.trip_notes = travel.apply(sessions, self.state.trips if trips is None else trips, self.fixed, self.speed, self.light_gym, self.state.shifts)
        fast = {s.day - timedelta(1) for s in sessions if s.workout.hard and s.workout.sport == "Run"}
        for s in sessions:                       # no heavy deadlift the day before a hard run
            if s.chosen and s.workout.kind == "gym_pull" and s.day in fast:
                s.workout = lib.strength("pull", self.season.stage(s.day), self.book, s.day, light_legs=True)
        return sorted(sessions, key=lambda s: (s.day, s.slot))

    def light_gym(self, s):
        return lib.strength(s.workout.kind.removeprefix("gym_"), "recovery", self.book, s.day)

    def solve_trip(self, trip):
        """The trip with places for what it displaces."""
        state, others = self.state, [t for t in self.state.trips if t.start != trip.start]
        sessions = self.chosen(trips=others)
        on = {e.external_id for e in self.events}
        sessions = [s for s in sessions if s.day < self.today or s.key not in state.pushed or s.key in on]       # deleted on the calendar
        closed = {D(d) for d, r in state.rests.items() if not r.off}.union(*(travel.span(travel.first_day(t), t.end) for t in others))
        finished = {e.external_id for e in self.events if e.paired_activity_id}
        return travel.solve(trip, sessions, self.fixed | finished, self.today + timedelta(bool(self.trained)), self.until, self.cfg.days.rest, closed,
                            {*travel.shifted(state.shifts), *(d for t in others for d in travel.eased(t))}, [r.day for r in planner.read_races(self.events, self.today)])

    def current(self):
        base = self.base()
        baseline = defaultdict(float)
        for s in base:
            baseline[_monday(s.day)] += s.workout.load
        first = _monday(self.start)
        lifted = {}                              # planned gym has no load in the weekly budget, so what was recorded for it does not count either
        for g in self.gym:
            lifted[g.day] = lifted.get(g.day, 0) + g.recorded
        actual = {d: max(0, v - lifted.get(d, 0)) for d, v in self.actual.items()}
        baseline[first] += sum(v for d, v in actual.items() if first <= d < self.start)
        sessions = self.chosen(base)
        finished = []
        for s in sessions:
            if s.workout.kind.startswith("gym_") and (done := results(self.book, s.day)):
                s.logged = True
                s.workout.description += RESULTS + "\n".join(done)
                finished.append((s, s.workout))
        notes = [*self.growth_notes, *([self.rest_note] if self.rest_note else [])]
        notes += [f"{d}: full rest day: {r.why}. {r.about}".strip() for d, r in self.state.rests.items() if not r.off and d >= str(self.today)]
        planned = {s.key: s.workout for s in sessions}
        notes += apply_sickness(sessions, self.state.sick, self.today, self.speed, self.light_gym)
        ill = {s.key for s in sessions if s.workout is not planned[s.key]}
        notes += spacing(sessions, self.today, self.actual, self.speed)   # after illness: a cancelled run needs no room
        sessions, more = adapt(sessions, dict(baseline), self.today, actual, self.state.impromptu,
                               self.tired, self.cfg, self.speed)
        for s in sessions:           # a session the rules above left alone may be harder; fatigue since then takes that back
            t = self.state.tuned.get(str(s.day))
            fine = s.day < self.today or self.over and s.day == self.today or not self.signals
            if t and t.key == s.key and not t.off and not s.chosen and fine and s.key not in ill and s.workout is planned[s.key] and (new := lib.harder(s.workout, self.speed)):
                s.workout = new
                new.description = f"Harder than planned: {t.why}.\n{new.description}"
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
