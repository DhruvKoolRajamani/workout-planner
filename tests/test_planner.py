import re
from copy import copy
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import pytest

from workout_planner import library as lib
from workout_planner import dashboard, health, planner, progress, recovery, shortcut, sync, travel
from workout_planner import strength, weather
from workout_planner.adapt import adapt, apply_sickness, cap_growth, impromptu_load, spacing
from workout_planner import actions
from workout_planner.actions import parse_day, parse_sets
from workout_planner.app import completed_load
from workout_planner.config import athlete_config
from workout_planner.models import CategoryLoad, Entry, FatigueTest, Event, ExtraSport, HealthDay, Hour, Illness, LiftLog, LoadSummary, Phone, Pushed, RawActivity, Settings, SignUp, State, TripForm, Wellness

SPEED, START = 2.9, date(2026, 12, 30)
CFG = athlete_config(Settings())
MINE = {"bench": 200, "deadlift": 330, "pec_fly": 90, "lateral_raise": 15, "plate_rotation": 35, "row": 55, "pulldown": 100, "curl": 30, "hammer_curl": 30}
LOADS = [150, 150, 165, 180, 125, 165, 180, 200, 140, 180, 200, 220, 150, 200, 220, 240, 170, 220, 240, 260, 210, 120]
RECOVERY = {4, 8, 12, 16}


def calendar():
    ev, monday = [], date(2026, 12, 28)
    mk = lambda d, end, cat, **k: ev.append(Event(start_date_local=f"{d}T00:00:00", end_date_local=f"{end}T00:00:00", category=cat, **k))
    for i, load in enumerate(LOADS):
        d = monday + timedelta(7 * i)
        for sport in ("Ride", "Run"):
            mk(d, d + timedelta(1), "TARGET", type=sport, load_target=load, name="Weekly")
        if i in RECOVERY:
            mk(d, d + timedelta(1), "NOTE", name="Recovery Week")
    mk(monday, date(2027, 3, 29), "PLAN", tags=["Base"])
    mk(date(2027, 3, 29), date(2027, 5, 17), "PLAN", tags=["Build"])
    mk(date(2027, 5, 17), date(2027, 5, 31), "PLAN", tags=["Peak"])
    mk(date(2027, 5, 29), date(2027, 5, 30), "RACE_B", type="Run", distance=42195.0, name="Marathon")
    mk(date(2027, 4, 3), date(2027, 4, 4), "RACE_B", type="Run", distance=21097.0, moving_time=7200, name="Half")
    mk(date(2027, 2, 27), date(2027, 2, 28), "RACE_B", type="Ride", distance=100000.0, name="100k ride")
    mk(date(2027, 1, 23), date(2027, 1, 24), "RACE_C", type="Run", distance=5000.0, name="Parkrun")
    return ev


def season():
    return planner.season(calendar(), CFG, SPEED, START, START)


def make(profile="marathon"):
    cfg = CFG.model_copy(update={"plan": CFG.plan.model_copy(update={"profile": profile})})
    return planner.generate(season(), cfg, SPEED, START, strength.LiftBook((), MINE))


def stored(sessions):
    """What the server would hold after a push."""
    return [Event(**sync.body(s).model_dump(), id=i) for i, s in enumerate(sessions)]


def pushed(sessions):
    return {s.key: Pushed(sent=sync.fingerprint(sync.body(s)), stored=sync.fingerprint(sync.body(s))) for s in sessions}


@pytest.mark.parametrize("profile", ["marathon", "as_written"])
def test_schedule_rules(profile):
    s = make(profile)
    assert planner.check(s) == []
    assert min(x.day for x in s) == START and max(x.day for x in s) < date(2027, 5, 30)


def test_volume_is_bounded():
    rows = planner.weekly_rows(season().targets, make())
    longs = [r.long_km for r in rows if r.long_km]
    best = longs[0]
    for x in longs[1:]:
        assert x <= best + 2.5
        best = max(best, x)
    for r in rows:
        assert r.total_min <= 9.7 * 60
        assert r.run_load + r.ride_load <= r.week.target * 1.05


def test_step_text_and_units():
    for s in make():
        if s.workout.sport not in ("Run", "Ride"):
            assert not re.search(r"^\s*-", s.workout.description, re.M)
            continue
        steps = [l for l in s.workout.description.splitlines() if l.startswith("- ")]
        assert steps
        unit = r"% Pace" if s.workout.sport == "Run" else r"%"
        for l in steps:
            assert re.fullmatch(r"- [A-Za-z][A-Za-z ,2-]* (\d+m)?(\d+s)?([\d.]+mi)? \d+-\d+" + unit, l), l


def test_push_twice_is_a_no_op():
    s = make()
    d = sync.diff(s, [], {}, START)
    assert len(d.create) == len(s)
    d = sync.diff(s, stored(s), pushed(s), START)
    assert (d.create, d.update, d.delete, d.same) == ([], [], [], len(s))
    # Even with the local state file lost, nothing is duplicated.
    assert sync.diff(s, stored(s), {}, START).create == []


def test_athlete_edits_and_deletions_win():
    s = make()[:4]
    remote = stored(s)
    remote[0] = remote[0].model_copy(update={"name": "My own ride"})
    d = sync.diff(s, remote[:3], pushed(s), START)
    assert not d.create and not d.update and len(d.kept) == 2


def test_foreign_events_are_never_touched():
    s = make()[:3]
    d = sync.diff(s, [e.model_copy(update={"id": 9}) for e in calendar()], {}, START)
    assert not d.delete and not d.update


def run_adapt(sessions, today, actual=None, impromptu=(), tired=None):
    base = {}
    for s in make():
        m = s.day - timedelta(s.day.weekday())
        base[m] = base.get(m, 0) + s.workout.load
    return adapt(sessions, base, today, actual or {}, list(impromptu), tired, CFG, SPEED)


def on_plan(sessions, monday, today):
    a = {}
    for s in sessions:
        if monday <= s.day < today:
            a[s.day] = a.get(s.day, 0) + s.workout.load
    return a


def test_hard_squash_before_long_run_eases_it_and_trims_week():
    monday, friday = date(2027, 1, 4), date(2027, 1, 8)
    s = make()
    before = sum(x.workout.load for x in s if friday <= x.day <= monday + timedelta(6))
    squash = ExtraSport(date=friday, sport="squash", minutes=60, rpe=8, load=impromptu_load(60, 8))
    s, notes = run_adapt(s, friday, on_plan(s, monday, friday), [squash])
    after = sum(x.workout.load for x in s if friday <= x.day <= monday + timedelta(6))
    assert before - after >= 45 and any("Long run" in n for n in notes)
    assert planner.check(s) == []


def test_skipped_days_are_not_made_up():
    s = make()
    plan = [x.workout.name for x in s]
    s, notes = run_adapt(s, date(2027, 1, 8), {})
    assert notes == [] and [x.workout.name for x in s] == plan


def test_gentle_extra_changes_nothing_hard():
    yoga = ExtraSport(date="2027-01-08", sport="yoga", minutes=30, rpe=2, load=impromptu_load(30, 2))
    s = make()
    s, notes = run_adapt(s, date(2027, 1, 8), on_plan(s, date(2027, 1, 4), date(2027, 1, 8)), [yoga])
    assert not any("Long run" in n for n in notes)


def test_signs_of_fatigue_add_up():
    g, t = CFG.guardrails, date(2027, 2, 1)
    row = lambda n, **k: Wellness(**{"id": t - timedelta(n), "ctl": 40, "atl": 45, **k})
    points = lambda rows, *a, **k: recovery.score(recovery.signals(rows, t, g, *a, **k))
    assert points([row(1)]) == 0
    assert points([row(1, atl=49)]) == 1 and points([row(1, atl=53)]) == 2
    assert points([row(0, atl=70), row(1)]) == 0                       # today's row counts planned load
    assert points([row(1)], done=150) == 2                             # but what was done today counts for tomorrow
    assert points([row(1, atl=49)], recovery.felt("tired")[0]) == 2 and points([row(1, atl=49)], recovery.felt("fresh")[0]) == 0
    assert points([row(1)], recovery.felt("exhausted")[0]) == 2 and points([row(1, atl=49)], None, [5, 8]) == 2
    low = recovery.signals([row(n, hrv=40 if n < 3 else 60, hrvSDNN=40 if n < 3 else 60, restingHR=58 if n < 3 else 48) for n in range(30)], t, g)
    assert [s.text.split(" ")[0] for s in low] == ["HRV", "resting"] and recovery.score(low) == 2
    assert points([Wellness(id=t - timedelta(1), ctl=5, atl=11)]) <= 1     # somebody who just started


def test_every_week_has_a_full_rest_day():
    used = {s.day for s in make()}
    day = date(2027, 1, 4)
    while day < date(2027, 5, 24):
        week = [day + timedelta(n) for n in range(7)]
        assert set(week) - used, day
        day += timedelta(7)
    race_days = {r.day for r in planner.read_races(calendar(), START)}
    assert all(d in race_days or d + timedelta(1) in race_days for d in used if d.weekday() == CFG.days.rest)


def test_a_cleared_day_trades_places_with_the_rest_day():
    tue, wed, fri, sun = (date(2027, 1, d) for d in (5, 6, 8, 10))
    r = recovery.clear(make(), wed, "x", CFG.days.rest, sun)
    after = recovery.apply(make(), {str(wed): r})
    assert not [s for s in after if s.day == wed] and [s for s in after if s.day == fri] and planner.check(after) == []
    assert len(r.moved) + len(r.dropped) == len([s for s in make() if s.day == wed])
    late = recovery.clear(make(), sun, "x", CFG.days.rest, sun)        # the rest day has passed: nothing is made up
    assert not late.moved and late.dropped and late.about.startswith("Left out")
    assert len(recovery.apply(make(), {str(wed): r.model_copy(update={"off": True})})) == len(make())
    rests = {str(wed): r}
    recovery.release(rests, next(iter(r.moved)))
    assert len(rests[str(wed)].moved) == len(r.moved) - 1


def rest_app(today, atl=40, picked=(), **state):
    from types import SimpleNamespace as NS
    from workout_planner.app import App
    app = NS(state=State(**state), today=today, until=date(2027, 1, 10), cfg=CFG, events=[], activities=[], gym=[], actual={today - timedelta(1): 60},
             wellness=[Wellness(id=today - timedelta(n), ctl=40, atl=atl) for n in range(3)])

    def chosen():
        out = make()
        for s in out:
            s.chosen = s.key in picked
        return recovery.apply(out, app.state.rests)
    app.chosen = chosen
    app.rest = lambda *a: App.rest(app, *a)
    app.decide_rest = lambda: App.decide_rest(app)
    app.decide_rest()
    return app


def test_a_rest_day_is_decided_once_and_can_be_undone(monkeypatch):
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    wed = date(2027, 1, 6)
    here = lambda app, d=wed: [s for s in app.chosen() if s.day == d]
    assert here(rest_app(wed)) and not here(rest_app(wed, atl=53))
    app = rest_app(wed)
    assert "full rest day" in actions.feel(app, "exhausted") and not here(app)
    actions.train_anyway(app, wed)
    app.decide_rest()
    assert here(app)
    with pytest.raises(actions.Refused):
        actions.train_anyway(app, wed)
    actions.feel(app, "tired")
    assert here(app) and app.tired == "you feel tired"                 # one sign eases, two make a rest day
    actions.rest_day(app, wed)
    assert not here(app) and "your choice" == app.state.rests[str(wed)].why
    actions.feel(app, "fresh")
    assert not here(app)                                               # your own rest day stays
    keys = [s.key for s in here(rest_app(wed))]
    mine = rest_app(wed, atl=53, picked=keys)
    assert here(mine) and "you picked" in mine.rest_note
    actions.feel(mine, "exhausted")
    assert not here(mine)
    after = rest_app(wed, atl=53)
    after.state.rests, after.actual = {}, {wed: 60}                    # trained already: tomorrow is the rest day
    after.decide_rest()
    assert here(after) and not here(after, wed + timedelta(1))
    again = rest_app(wed, atl=53)
    again.state.rests, again.actual = {}, {}                           # yesterday was a day off: easier, not off again
    again.decide_rest()
    assert here(again) and again.tired
    assert not rest_app(wed, atl=53, sick=[Illness(start=wed)]).state.rests


def test_bad_input():
    for args in ((60, 11), (0, 5)):
        with pytest.raises(ValueError):
            impromptu_load(*args)


class FakeClient:
    def __init__(self, parse=True):
        self.made, self.parse = [], parse

    def create_event(self, b):
        self.made.append(b)
        steps = [1] if self.parse and b.type in ("Run", "Ride") else []
        return Event(**b.model_dump(), id=len(self.made), workout_doc={"steps": steps})


def test_canary_stops_a_bad_bulk_write():
    s = make()
    for parse, count in ((True, len(s)), (False, 1)):
        c, state = FakeClient(parse), State()
        r = sync.apply(c, sync.diff(s, [], {}, START), state, lambda: None)
        assert len(c.made) == count == len(state.pushed) and bool(r) != parse


def hour(temp=10, code=1, prob=0, rain=0, light=1):
    return Hour(temp=temp, code=code, prob=prob, rain=rain, light=light)


@pytest.mark.parametrize("sport,kw,indoor", [
    ("Run", {}, False), ("Run", {"temp": -1}, True), ("Run", {"temp": 26}, True), ("Run", {"temp": 0}, False),
    ("Run", {"temp": 25}, False), ("Run", {"code": 3}, True), ("Run", {"rain": 0.2, "code": 51}, True),
    ("Run", {"light": 0}, True), ("Ride", {"temp": 15}, True), ("Ride", {"temp": 16}, False),
    ("Ride", {"temp": 35, "code": 3}, False), ("Ride", {"temp": 36}, True)])
def test_weather_rules(sport, kw, indoor):
    day = date(2027, 1, 9)
    assert weather.decide(sport, 60, day, {day: {h: hour(**kw) for h in range(24)}}, CFG)[0] is indoor
    assert weather.decide(sport, 60, day, {}, CFG) is None


def test_weather_needs_the_whole_session_to_fit():
    day = date(2027, 1, 9)
    days = {day: {h: hour(code=1 if h == 13 else 61) for h in range(24)}}
    assert weather.decide("Run", 60, day, days, CFG)[0] is False
    assert weather.decide("Run", 110, day, days, CFG)[0] is True


def test_sickness_rests_then_ramps():
    s = make()
    sick = [Illness(start="2027-01-04", end="2027-01-08", fever=True)]
    light = lambda x: lib.strength("push", "recovery", strength.LiftBook(), x.day)
    before = {x.key: x.workout.load for x in s}
    apply_sickness(s, sick, date(2027, 1, 4), SPEED, light)
    for x in s:
        if date(2027, 1, 4) <= x.day <= date(2027, 1, 8):
            assert x.workout.sport == "Rest"
        elif date(2027, 1, 8) < x.day <= date(2027, 1, 16):
            assert not x.workout.hard and x.workout.load <= max(before[x.key], 28)
        else:
            assert x.workout.load == before[x.key]


def test_growth_is_capped_after_a_break():
    s, today = make(), date(2027, 1, 18)
    weeks = [date(2027, 1, 18) - timedelta(7 * n) for n in range(5)]
    low, normal = {m: 60 for m in weeks}, {m: 400 for m in weeks}
    assert cap_growth(s, normal, normal, today, CFG, SPEED, date(2026, 12, 28)) == []
    assert cap_growth(s, low, low, today, CFG, SPEED, date(2026, 12, 28))
    assert sum(x.workout.load for x in s if weeks[0] <= x.day < weeks[0] + timedelta(7)) < 190


def test_picked_long_run_replaces_the_planned_one():
    s = make()
    thursday = next(x for x in s if x.day == date(2027, 1, 7) and x.slot == "ride")
    thursday.workout, thursday.chosen = lib.long_run(SPEED, 9), True
    spacing(s, date(2027, 1, 6), {}, SPEED)
    assert next(x for x in s if x.day == date(2027, 1, 9)).workout.kind == "easy_run"


def test_weights_follow_the_log():
    d = date(2027, 2, 1)
    log = lambda day, ex, sets, rpe=None: LiftLog(date=day, exercise=ex, sets=sets, rpe=rpe)
    assert "145 lb" in strength.line("bench", "volume", strength.LiftBook((), MINE), d)
    stronger = strength.LiftBook([log("2027-01-11", "bench", [[155, 10], [155, 10]], 8)], MINE)
    assert "150 lb" in strength.line("bench", "volume", stronger, d)
    assert "145 lb" in strength.line("bench", "volume", stronger, date(2027, 1, 11))   # not rewritten in hindsight
    assert strength.LiftBook([log("2027-01-06", "row", [[65, 12]] * 3)], MINE).accessory("row", d) == 70
    assert strength.LiftBook([log("2027-01-06", "row", [[65, 9]] * 3)], MINE).accessory("row", d) == 65
    assert strength.LiftBook([log("2027-01-06", "row", [[65, 6]] * 3)], MINE).accessory("row", d) == 60
    assert strength.LiftBook([log("2027-01-06", "pullup", [[0, 8]] * 3)], MINE).accessory("pullup", d) == 5


def test_parsing():
    assert parse_sets(["135x8", "bwx6", "@8"]) == Entry(sets=[(135, 8), (0, 6)], rpe=8)
    for bad in (["135"], ["@8"], ["135x8", "@11"]):
        with pytest.raises(ValueError):
            parse_sets(bad)
    wed = date(2026, 12, 30)
    assert parse_day("sat", wed) == date(2027, 1, 2) and parse_day("wed", wed) == wed


def test_every_choice_builds():
    for name in lib.POOL:
        w = planner.pick(name, START, SPEED, strength.LiftBook())
        assert w.minutes or name == "rest"


def test_completed_load_ignores_wellness():
    class Client:
        def summary(self, a, b):
            assert a == b
            return [LoadSummary(training_load=7)] if a == START else []

        def wellness(self, *_):
            raise AssertionError("wellness includes planned load")

    assert completed_load(Client(), START - timedelta(1), START) == {START - timedelta(1): 0, START: 7}


def test_logged_gym_session_is_updated_even_when_past_and_paired():
    s = [x for x in make() if x.slot == "gym"][:1]
    remote, sent = stored(s), pushed(s)
    remote[0] = remote[0].model_copy(update={"paired_activity_id": "1"})
    s[0].workout.description += "\n\nWHAT I DID\nRow: 65 lb x 12"
    later = s[0].day + timedelta(1)
    assert sync.diff(s, remote, sent, later).update == []
    s[0].logged = True
    assert len(sync.diff(s, remote, sent, later).update) == 1


def gym_app(log=(), today=date(2027, 1, 6)):
    """An athlete whose plan holds push on Monday, pull on Wednesday and legs on Thursday."""
    from types import SimpleNamespace as NS
    app = NS(state=State(lifts=list(log)), today=today, start=START, until=date(2027, 1, 10), events=[], deleted=[], read_lifts=lambda: None)
    app.client = NS(delete_event=app.deleted.append)

    def chosen():
        out = [x for x in make() if x.slot == "gym"]
        for x in out:
            x.day = app.state.moves.get(x.key, x.day)
        return out
    app.chosen = chosen
    return app


def test_a_gym_log_finds_its_planned_session(monkeypatch):
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    did = Entry(sets=[(100, 8)])
    app = gym_app()
    assert "in the planned pull session" in actions.gym(app, "today", {"row": did}) and not app.state.moves and not app.state.added
    app = gym_app(today=date(2027, 1, 5))        # Tuesday: Wednesday's pull was done a day early
    assert "planned for Wednesday" in actions.gym(app, "today", {"chinup": did, "row": did, "plank": did})
    assert app.state.moves == {"wp:2027-01-06:gym": app.today} and not app.state.added
    actions.gym(app, "today", {"curl": did})     # more of the same day joins it
    assert len(app.state.moves) == 1 and not app.state.added
    for ex in ("chinup", "row", "plank", "curl"):
        actions.delete_lift(app, app.today, ex)
    assert app.state.moves == app.state.linked == {}
    monday = [LiftLog(date="2027-01-04", exercise="bench", sets=[(100, 8)])]
    app = gym_app(monday, date(2027, 1, 5))      # push is done already, so more pushing is extra
    assert "extra push" in actions.gym(app, "today", {"plank": did, "dip": did})
    assert [(x.pick, x.auto) for x in app.state.added] == [("push", True)] and not app.state.moves
    actions.gym(app, "today", {"row": did, "curl": did})
    assert [x.pick for x in app.state.added] == ["pull"]                # by now mostly pulling


def test_clearing_past_results_cleans_the_calendar(monkeypatch):
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    s = [x for x in make() if x.slot == "gym"][:1]
    later, plain = s[0].day + timedelta(1), s[0].workout.description
    s[0].workout.description += sync.RESULTS + "Row: 65 lb x 12"
    remote, sent = stored(s), pushed(s)
    s[0].workout.description = plain
    assert len(sync.diff(s, remote, sent, later).update) == 1
    assert sync.diff(s, stored(s), pushed(s), later).update == []
    app = gym_app(today=date(2027, 1, 6))
    actions.gym(app, "2027-01-05", {"plank": Entry(sets=[(0, 60)])}, "legs")
    actions.delete_lift(app, "2027-01-05", "plank")
    app = gym_app([LiftLog(date="2027-01-04", exercise="bench", sets=[(100, 8)])])
    actions.gym(app, "2027-01-05", {"dip": Entry(sets=[(0, 8)])})
    e = Event(id=9, start_date_local="2027-01-05T00:00:00", external_id="wp:2027-01-05:extra1")
    app.events, app.state.pushed = [e], {e.external_id: Pushed(sent=sync.fingerprint(e), stored=sync.fingerprint(e))}
    actions.delete_lift(app, "2027-01-05", "dip")
    assert app.deleted == [9] and not app.state.pushed and not app.state.added


def test_exercises_take_turns_every_four_weeks():
    start = date(2026, 12, 28)
    for which in strength.SESSIONS:
        blocks = [strength.exercises(which, start + timedelta(28 * n)) for n in range(3)]
        assert blocks[0] == strength.exercises(which, start + timedelta(27)) != blocks[1] != blocks[2]
        assert {ex for b in blocks for ex in b} <= set(actions.EXERCISES)
        assert strength.kind_of(blocks[1]) == which
    assert "bench" in strength.exercises("push", start) and "bench" in strength.exercises("push", start + timedelta(28))
    assert strength.kind_of(["plank"]) is None


def test_progress_is_shown_against_the_last_time():
    assert strength.change("bench", [(135, 8), (135, 7)], [(130, 8), (130, 8)]) == "+5 lb, -1 rep"
    assert strength.change("plank", [(0, 60)], [(0, 45)]) == "+15 s"
    assert strength.change("row", [(65, 8)], [(65, 8)]) == "same as last time"
    assert "30-45 s" in strength.line("side_plank", "volume", strength.LiftBook(), START)


def test_speed_work_builds_towards_the_half():
    p, hard = season().program, {}
    for s in make():
        if s.workout.kind == "quality_run":
            hard.setdefault(planner._monday(s.day), s.workout.name)
    before = [name for monday, name in sorted(hard.items()) if monday < date(2027, 3, 29)]
    first = lambda text: next(i for i, name in enumerate(before) if text in name)
    assert first("Hill repeats") < first("VO2 max") < first("Half-marathon pace")
    assert sum("VO2 max" in name for name in before) >= 2
    assert p[date(2026, 12, 28)].focus == p[date(2027, 1, 4)].focus == "strides"              # an easy start
    assert any("strides" in s.workout.name for s in make() if s.slot == "run" and s.day > date(2027, 1, 11))
    assert planner.check(make()) == []


def test_results_text():
    book = strength.LiftBook([LiftLog(date="2026-12-31", exercise="pullup", sets=[[0, 6], [0, 5]], rpe=8)])
    assert strength.results(book, date(2026, 12, 31)) == ["Wide pull-up: bodyweight x 6, bodyweight x 5 (RPE 8)"]
    assert strength.results(book, date(2027, 1, 1)) == []


def test_changing_sport_replaces_the_event():
    class Client(FakeClient):
        gone, changed = [], []

        def delete_event(self, i):
            self.gone.append(i)

        def update_event(self, i, b):
            self.changed.append(i)
            return self.create_event(b)

    s = make()[:1]
    remote, state = stored(s), State(pushed=pushed(s))
    s[0].workout = lib.strength("push", "volume", strength.LiftBook(), START)
    c = Client()
    r = sync.apply(c, sync.diff(s, remote, state.pushed, START), state, lambda: None)
    assert (c.gone, c.changed, len(c.made), r) == ([0], [], 1, [])
    assert s[0].key in state.pushed


def test_completed_work_raises_the_weight_and_light_weeks_do_not_lower_it():
    d = date(2027, 2, 1)
    log = lambda sets, rpe=None: strength.LiftBook([LiftLog(date="2027-01-11", exercise="bench", sets=sets, rpe=rpe)], MINE)
    assert "150 lb" in strength.line("bench", "volume", log([[145, 8]] * 3, 8), d)
    assert "145 lb" in strength.line("bench", "volume", log([[145, 8], [145, 8], [145, 6]], 8), d)
    assert "145 lb" in strength.line("bench", "volume", log([[115, 6]] * 2, 5), d)
    assert "130 lb" in strength.line("bench", "volume", log([[145, 7], [145, 6]], 10), d)


def test_short_tempo_ride_is_still_a_tempo_ride_or_refused():
    assert lib.ride(50, tempo=True).kind == lib.ride(75, tempo=True).kind == "tempo_ride"
    assert lib.ride(50, tempo=True).minutes == 50
    with pytest.raises(actions.Refused):
        actions.selection("tempo-ride", 45)


def test_start_over_deletes_only_upcoming_planner_events(monkeypatch):
    from types import SimpleNamespace as NS
    day = lambda i, d, key, **k: Event(id=i, start_date_local=f"{d}T00:00:00", external_id=key, **k)
    events = [day(1, "2026-12-30", "wp:a:run"), day(2, "2026-12-29", "wp:b:run"), day(3, "2027-01-04", None),
              day(4, "2026-12-30", "wp:c:ride", paired_activity_id="x"), day(5, "2027-01-09", "wp:d:run")]
    deleted, lift = [], LiftLog(date="2026-12-29", exercise="bench", sets=[(100, 5)])
    made = Pushed(sent={"day": "2026-12-30"}, stored={"day": "2026-12-30"})
    app = NS(events=events, today=date(2026, 12, 30), monday=date(2026, 12, 28), until=None, client=NS(delete_event=deleted.append), save=lambda: None,
             state=State(lifts=[lift], choices={"wp:a:run": {"pick": "rest"}}, pushed={k: made for k in ("wp:a:run", "wp:b:run", "wp:c:ride", "wp:d:run", "wp:gone:run")}))
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    assert "Deleted 2" in actions.start_over(app)
    assert deleted == [1, 5] and app.state.until == date(2027, 1, 3) and app.state.lifts == [lift] and not app.state.choices
    assert set(app.state.pushed) == {"wp:b:run", "wp:c:ride"}


def test_same_day_runs_get_a_later_start_time():
    from datetime import datetime
    s = next(x for x in make() if x.workout.sport == "Run")
    s.day = START
    at = lambda h, m, d=START: sync.timed(s, datetime(d.year, d.month, d.day, h, m)).start_date_local
    assert at(16, 33) == f"{START}T17:30:00"
    assert at(23, 40) == f"{START}T23:55:00"
    assert at(16, 33, START - timedelta(1)) == f"{START}T00:00:00"
    assert sync.fingerprint(sync.timed(s, datetime(START.year, START.month, START.day, 9))) == sync.fingerprint(sync.body(s))


# ---------- other athletes ----------

def targets(run, ride, weeks=20, phase="Base"):
    out, monday = [], date(2027, 1, 4)
    for i in range(weeks):
        d = monday + timedelta(7 * i)
        for sport, load in (("Run", run), ("Ride", ride)):
            if load:
                out.append(Event(start_date_local=f"{d}T00:00:00", category="TARGET", type=sport, load_target=load))
    out.append(Event(start_date_local="2027-01-04T00:00:00", end_date_local="2027-09-01T00:00:00", category="PLAN", tags=[phase]))
    return out


def new_plan(events=(), speed=2.6, today=date(2027, 1, 6), settings=None, **kw):
    cfg = athlete_config(Settings(**settings or {}))
    s = planner.season(list(events), cfg, speed, today, today, **kw)
    return s, planner.generate(s, cfg, speed, today)


@pytest.mark.parametrize("run, ride", [(60, 0), (120, 0), (300, 0), (0, 60), (0, 200), (0, 450), (80, 40), (150, 150), (250, 20), (40, 300)])
@pytest.mark.parametrize("phase", ["Base", "Build", "Peak"])
def test_derived_plans_are_safe_and_follow_the_targets(run, ride, phase):
    plan, sessions = new_plan(targets(run, ride, phase=phase))
    assert plan.source == "plan" and planner.check(sessions) == []
    sports = {s.workout.sport for s in sessions}
    assert ("Run" in sports) is bool(run) and ("Ride" in sports) is bool(ride)
    for r in planner.weekly_rows(plan.weeks, sessions)[1:]:
        assert 0.6 * r.week.target <= r.run_load + r.ride_load <= 1.3 * r.week.target, r
        assert sum(s.workout.hard for s in sessions if planner._monday(s.day) == r.week.start) <= 3
    assert all(s.day >= date(2027, 1, 6) for s in sessions)


def test_nothing_personal_leaks_into_another_athletes_plan():
    _, sessions = new_plan(targets(250, 200, phase="Build"))
    text = "\n".join(s.workout.description for s in sessions) + "".join(about for about, _ in lib.POOL.values())
    text += lib.quality_run(2.6, "half_10").description + lib.quality_run(2.6, "vo2_4x4").description
    for mine in ("sub-2", " bpm", "145 lb", "./wp"):
        assert mine not in text
    assert "choose a weight" in text


def test_without_an_annual_plan_recent_training_sets_the_load():
    plan, sessions = new_plan(recent=(100, 0))
    assert plan.source == "recent" and {s.workout.sport for s in sessions} & {"Run", "Ride"} == {"Run"}
    assert [w.run_target for w in plan.targets[:4]] == [105, 110, 116, 85] and planner.check(sessions) == []
    beginner, _ = new_plan()
    assert beginner.targets[0].target < 80
    rider, sessions = new_plan(can_run=False)
    assert rider.targets[0].run_target == 0 and "Run" not in {s.workout.sport for s in sessions}
    old = [e for e in targets(100, 0) if e.category == "TARGET"]          # a plan that ended long ago
    assert new_plan(old, today=date(2028, 1, 5), recent=(100, 0))[0].source == "recent"


@pytest.mark.parametrize("goal, days", [("5k", 40), ("half", 80), ("marathon", 120), ("ride", 100), ("10k", 3)])
def test_goal_race_from_the_form_shapes_the_season(goal, days):
    today = date(2027, 1, 6)
    race = today + timedelta(days)
    plan, sessions = new_plan(recent=(0, 200) if goal == "ride" else (200, 0), goal=goal, race_day=race)
    assert planner.check(sessions) == [] and plan.races[planner._monday(race)].day == race
    assert not any(s.workout.hard for s in sessions if -planner.RECOVERY[planner.RACES[goal].kind] <= (race - s.day).days <= 2)
    assert not any(s.day == race for s in sessions) and (race.weekday() == 0 or any(s.day == race - timedelta(1) for s in sessions))
    assert plan.program[planner._monday(race)].focus == "race" and [x.day for x in planner.explain(plan, today)] == [race]
    if days > 30:
        by = {w.start: w.target for w in plan.targets}
        assert by[planner._monday(race)] < max(by.values()) * 0.7


def test_several_races_shape_one_season():
    plan, s = season(), make()
    by = {x.name: x for x in planner.read_races(calendar(), START)}
    assert planner.key_race(list(by.values())) == by["Marathon"] and by["Half"].target == "2:00:00" and by["Marathon"].target is None
    assert planner.key_race([by["Marathon"], by["Half"].model_copy(update={"priority": "A"})]).name == "Half"
    assert [x.name for x in plan.small] == ["Parkrun"] and len(plan.races) == 3
    for race in by.values():
        before, after = (1, planner.RECOVERY[race.kind] // 2) if race.priority == "C" else (2, planner.RECOVERY[race.kind])
        assert not [x for x in s if x.workout.hard and -after <= (race.day - x.day).days <= before], race.name
        assert not [x for x in s if x.day == race.day and x.workout.sport in ("Run", "Ride")]
    # Never more than the calendar says, and in the marathon taper clearly less than before it.
    assert all(w.target <= target.target + 1 for w, target in zip(plan.weeks, plan.targets))
    load = {w.start: w.target for w in plan.weeks}
    assert load[date(2027, 5, 24)] <= 0.5 * max(load.values()) + 1 and load[date(2027, 5, 17)] <= 0.6 * max(load.values()) + 1
    names = lambda a, b: {x.workout.name for x in s if a <= x.day < b and x.slot == "run"}
    assert any("Half-marathon pace" in n for n in names(date(2027, 2, 22), date(2027, 3, 31)))
    assert not any("Half-marathon pace" in n for n in names(date(2027, 4, 1), date(2027, 6, 1)))
    assert any("Marathon pace" in n for n in names(date(2027, 4, 12), date(2027, 5, 30)))


def test_goal_paces_come_from_the_target_time_within_reason():
    speed = lib.Speed(2.9)
    speed.goals = planner.goal_speeds(planner.read_races(calendar(), START))
    assert set(speed.goals) == {"half"} and speed.pace("half") == (99, 102) and "9:09 per mile" in lib.quality_run(speed, "half_10").description
    speed.goals = {"half": 4.5, "marathon": 1.5}             # out of reach, or far too easy
    assert speed.pace("half") == (99, 102) and speed.pace("marathon") == (74, 77)
    speed.goals = {}
    assert speed.pace("marathon") == lib.MP and "your goal" not in lib.quality_run(speed, "half_10").description


def test_little_time_and_injuries_are_respected():
    hours = {"start_weekly_hours": 4, "max_weekly_hours": 5, "gym": ["push"]}
    plan, sessions = new_plan(targets(300, 200), settings=hours)
    assert plan.targets[0].target == 500 and all(r.total_min <= 5.6 * 60 for r in planner.weekly_rows(plan.weeks, sessions))
    assert {s.workout.kind for s in sessions if s.slot == "gym"} == {"gym_push"}
    _, sessions = new_plan(targets(200, 200, phase="Build"), settings={"avoid": ["runs", "heavy-legs"]})
    assert not any(s.workout.sport == "Run" or s.workout.kind == "gym_legs" for s in sessions)
    _, sessions = new_plan(targets(200, 200, phase="Build"), settings={"avoid": ["fast-runs"]})
    assert {s.workout.kind for s in sessions if s.workout.sport == "Run"} == {"easy_run", "long_run"}


def test_storage_round_trip_is_one_compact_private_file(monkeypatch, tmp_path):
    import pyarrow.parquet as pq
    from workout_planner import state as st
    monkeypatch.setattr(st, "DATA", tmp_path)
    monkeypatch.setattr(st, "ATHLETES", tmp_path / "athletes.parquet")
    assert st.athletes() == [] and st.load("i1") == State()
    event = {"day": "2027-01-05", "sport": "Run", "name": "Easy", "description": "- Easy 40m 76-83% Pace\n\u00e9"}
    full = State(**{"approved": True, "until": "2027-01-10", "location": {"name": "X", "lat": 1.5, "lon": -2.0, "tz": "UTC"},
            "settings": {"timezone": "UTC", "publish_from": "2027-01-04", "days": CFG.days, "gym": [], "signed_up": True, "goal": "half",
                         "race_day": "2027-05-01", "run_hours": 0.0, "avoid": ["runs"], "lifts": {"bench": 150.0}, "injuries": "knee"},
            "choices": {"wp:2027-01-05:run": {"pick": "easy-run", "miles": 5.0, "indoor": False}, "wp:2027-01-06:ride": {"pick": "rest"}},
            "added": [{"date": "2027-01-07", "slot": "extra1", "pick": "push", "auto": True}], "moves": {"wp:2027-01-05:run": "2027-01-06"}, "linked": {"wp:2027-01-05:gym": "2027-01-05"},
            "impromptu": [{"date": "2027-01-04", "sport": "squash", "minutes": 60, "rpe": 8, "load": 100, "tracked": False}],
            "lifts": [{"date": "2027-01-04", "exercise": "bench", "sets": [[130.0, 8], [0.0, 6]], "rpe": None}],
            "sick": [{"start": "2027-01-01", "end": None, "fever": True, "note": ""}],
            "pushed": {"wp:2027-01-05:run": {"sent": event, "stored": {"day": "2027-01-05"}}}})
    st.save("i1", full)
    st.save("i2", State())
    st.save("i1", full)
    assert st.load("i1") == full and st.load("i2") == State() and st.athletes() == ["i1", "i2"]
    assert [p.name for p in tmp_path.iterdir() if p.suffix != ".lock"] == ["athletes.parquet"]
    assert pq.ParquetFile(st.ATHLETES).num_row_groups == 1 and st.ATHLETES.stat().st_mode & 0o777 == 0o600
    assert st.query("SELECT athlete, len(lifts) AS n FROM athletes ORDER BY 1") == [{"athlete": "i1", "n": 1}, {"athlete": "i2", "n": 0}]
    import pyarrow as pa                                     # a file from before a field existed still loads
    pq.write_table(pa.table({"athlete": ["i3"], "approved": [True]}), st.ATHLETES)
    assert st.load("i3") == State(approved=True)
    st.save("i1", full)
    assert st.load("i1") == full and st.load("i3").approved
    st.remove("i3")
    assert st.athletes() == ["i1"]


def test_the_models_refuse_what_does_not_fit():
    form = {"days": CFG.days, "gym": ["push"], "start_hours": 5, "max_hours": 8}
    assert actions.checked(SignUp, **form, lifts={"bench": {"weight": 100, "reps": 5}}).lifts["bench"].reps == 5
    for wrong in ({"start_hours": 9}, {"max_hours": 40}, {"gym": ["arms"]}, {"goal": "ultra"}, {"run_hours": -1}, {"avoid": ["everything"]},
                  {"days": {**CFG.days.model_dump(), "long": 7}}, {"lifts": {"curl": {"weight": 20, "reps": 5}}}, {"typo": 1}):
        with pytest.raises(actions.Refused):
            actions.checked(SignUp, **{**form, **wrong})
    with pytest.raises(ValueError):
        CFG.days.long = 3                                   # settings are replaced, never edited
    with pytest.raises(ValueError):
        State().until = "someday"                           # what is stored checks every change
    assert athlete_config(Settings(gym=[])).gym == () and len(athlete_config(Settings()).gym) == 3      # none chosen is not the same as not asked


def test_changing_the_answers_later_keeps_what_was_left_out(monkeypatch):
    from types import SimpleNamespace as NS
    old = Settings(signed_up=True, goal="half", run_hours=3, ride_hours=0, lifts={"bench": 150})
    app = NS(state=State(settings=old), today=START, base=lambda: [], read_lifts=lambda: None, plan_season=lambda: None)
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    form = {"days": CFG.days, "gym": [], "start_hours": 5, "max_hours": 8}
    actions.settings(app, SignUp(**form, lifts={"squat": {"weight": 200, "reps": 1}}))
    s = app.state.settings
    assert (s.goal, s.run_hours, s.ride_hours, s.gym, s.lifts) == ("half", 3, 0, [], {"bench": 150, "squat": 200})
    for wrong in ({"run_hours": 0}, {"race_day": START}, {"race_day": START + timedelta(400)}, {"goal": "ride", "race_day": START + timedelta(60)}):
        with pytest.raises(actions.Refused):
            actions.settings(app, SignUp(**{**form, **wrong}))
    app.state = State()
    with pytest.raises(actions.Refused, match="Fill in your city"):
        actions.settings(app, SignUp(**form))
    with pytest.raises(actions.Refused, match="Settings tab"):
        actions.upload(app)


def test_places_are_suggested_and_a_picked_one_is_used_as_it_is(monkeypatch):
    from types import SimpleNamespace as NS
    from workout_planner import weather
    row = {"name": "Boston", "latitude": 42.4, "longitude": -71.1, "timezone": "America/New_York", "admin1": "Massachusetts", "country_code": "US"}
    monkeypatch.setattr(weather.requests, "get", lambda *a, **k: NS(raise_for_status=lambda: None, json=lambda: {"results": [row, {**row, "latitude": 1}]}))
    found = weather.search("Bos")
    assert [(p.name, p.lat) for p in found] == [("Boston, Massachusetts, US", 42.4)] and weather.geocode("Bos") == found[0]
    monkeypatch.setattr(weather.requests, "get", lambda *a, **k: NS(raise_for_status=lambda: None, json=lambda: {}))
    assert weather.search("zz") == []
    app = NS(state=State(), athlete="i1", save=lambda: None)
    monkeypatch.setattr(actions, "App", lambda who: app)
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    assert actions.location(app, found[0]) == "Weather now follows Boston, Massachusetts, US" and app.state.location == found[0]
    with pytest.raises(actions.Refused, match="No place"):
        actions.location(app, "zz")


# ---------- fitness tests ----------

def test_a_fatigue_test_opens_the_session_and_keeps_its_length():
    from workout_planner.app import fatigue_tests
    from workout_planner.models import SportSettings
    speed = lib.Speed(2.926)
    run = SportSettings(types=["Run"], threshold_pace=2.926, sft_type="PACE", sft_duration=180, sft_target_percent=105)
    speed.tests = fatigue_tests([run, SportSettings(types=["Ride"], ftp=189, sft_type="POWER", sft_target_percent=105)])
    assert (speed.tests["Run"].label, speed.tests["Ride"].label) == ("8:44 per mile", "198 W")
    for w in (lib.long_run(speed, 8), lib.easy_run(speed, 40), lib.easy_run(speed, 30, strides=4), lib.quality_run(speed, "vo2_1min"),
              lib.ride(40), lib.ride(60, tempo=True), lib.vo2_ride()):
        new = lib.with_fatigue_test(w, speed)
        steps = [x for x in new.description.splitlines() if x.startswith("- ")]
        assert "Fatigue test, steady 3m 104-106%" in steps[1] and lib.STRAP in new.description and w.coaching in new.description
        assert new.blocks[0][1][0].seconds <= 1800 and -2 <= new.minutes - w.minutes <= 6      # Intervals.icu looks in the first 30 min
        assert (new.kind, new.hard, new.sport) == (w.kind, w.hard, w.sport) and not lib.can_test(new)
    assert not any(map(lib.can_test, (lib.mobility(), lib.rest_day(), lib.ftp_test(), lib.threshold_test_run(speed))))
    # a fixed test pace stays the same when the threshold improves; a sport without the test set up has none
    faster = run.model_copy(update={"threshold_pace": 3.07, "sft_threshold_pace": 2.926})
    assert fatigue_tests([faster])["Run"] == speed.tests["Run"].model_copy(update={"percent": 100})
    assert not fatigue_tests([run.model_copy(update={"sft_type": "NONE"}), SportSettings(types=["Ride"], sft_type="POWER")])


def test_adding_and_removing_a_fatigue_test(monkeypatch):
    from types import SimpleNamespace as NS
    s = next(x for x in make() if x.workout.sport == "Run")
    speed = lib.Speed(SPEED)
    app = NS(state=State(), today=START, speed=speed, cfg=CFG, chosen=lambda: [s])
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    with pytest.raises(actions.Refused, match="Submaximal Fatigue Test"):
        actions.fatigue_test(app, s.day)
    speed.tests = {"Run": 1}
    assert "added a fatigue test" in actions.fatigue_test(app, s.day) and app.state.tests == [s.key]
    with pytest.raises(actions.Refused, match="already"):
        actions.fatigue_test(app, s.day)
    actions.fatigue_test(app, s.day, on=False)
    assert app.state.tests == []
    app.cfg = CFG.model_copy(update={"avoid": ("fast-runs",)})
    for wrong in (lambda: actions.fatigue_test(app, s.day), lambda: actions.fatigue_test(app, s.day + timedelta(300)),
                  lambda: actions.can_do(NS(can_run=True, speed=speed, cfg=app.cfg), "threshold-test-run")):
        with pytest.raises(actions.Refused):
            wrong()
    assert actions.selection("ftp-test-20").indoor is True and actions.selection("ftp-test-20", indoor=False).indoor is False


# ---------- gym effort ----------

def lifted(day, rpe=None, load=15, minutes=45, name="Push + core"):
    return RawActivity(id=f"g{day}", type="WeightTraining", name=name, start_date_local=f"{day}T18:00:00", moving_time=minutes * 60, icu_training_load=load, icu_rpe=rpe)


def test_gym_counts_by_effort_when_that_is_more():
    d = date(2027, 1, 4)
    log = lambda day, rpe: LiftLog(date=day, exercise="bench", sets=[], rpe=rpe)
    one = lambda a, logs=(): recovery.gym_loads([a], logs)[0]
    assert one(lifted(d, 7)).load == 60 and one(lifted(d, 7, load=90)).load == 90
    assert one(lifted(d), [log(d, 8)]).load == 75                       # no overall rating: the logged exercises
    assert one(lifted(d)).load == recovery.USUAL
    both = recovery.gym_loads([lifted(d, 5), lifted(d + timedelta(2))], [])
    assert both[1].load == both[0].load and not both[1].rated            # an unrated one costs what yours usually do
    assert recovery.gym_loads([], [log(d, 7)])[0].load == 60             # the watch stayed off


def test_gym_effort_raises_fitness_and_fatigue():
    t = date(2027, 2, 1)
    rows = [Wellness(id=t - timedelta(1), ctl=40, atl=40)]
    gym = [recovery.gym_loads([lifted(t - timedelta(n), 7)], [])[0] for n in (1, 3, 5)]
    more, start = recovery.unseen(gym, []), recovery.steady(gym, 3)
    fit, tired = recovery.fitness(rows, t, None, more, start)
    assert fit > 40 and tired > 40 and recovery.percent((fit, tired)) > -15     # a normal week of lifting is no alarm
    assert recovery.percent(recovery.fitness(rows, t, None, more)) < recovery.percent((fit, tired))
    assert recovery.fitness(rows, t) == (40, 40)


# ---------- Apple Health ----------

def phone(**parts):
    return "\n".join("\n".join([k, *sum(([str(x) for x in col] for col in zip(*rows)), [])]) for k, rows in parts.items())


NIGHT = [("2027-01-04T23:00:00-05:00", "2027-01-05T02:00:00-05:00", "Core"), ("2027-01-05T02:00:00-05:00", "2027-01-05T03:00:00-05:00", "Deep"),
         ("2027-01-05T03:00:00-05:00", "2027-01-05T03:10:00-05:00", "Awake"), ("2027-01-04T23:30:00-05:00", "2027-01-05T01:00:00-05:00", "Asleep"),
         ("2027-01-04T22:00:00-05:00", "2027-01-05T07:00:00-05:00", "In Bed")]


def test_reads_what_the_phone_sends():
    tz, d = ZoneInfo("America/New_York"), date(2027, 1, 5)
    found, counts, problems = health.read(phone(hrv=[("2027-01-04T23:45:00-05:00", "50.04"), ("2027-01-05T02:30:00-05:00", "60,1 ms"), ("2027-01-05T15:00:00-05:00", 20)],
                                                sleep=NIGHT, steps=[("Jan 5, 2027 at 12:00\u202fAM", "10,250")], oxygen=[("2027-01-05", 0.97)]), tz)
    assert not problems and found == {d: {"sleep": 240, "core": 180, "deep": 60, "awake": 10, "hrv": 55.1, "steps": 10250, "oxygen": 97}, date(2027, 1, 4): {"hrv": None}}
    assert counts["sleep"] == 1
    codes = {"Core": 3, "Deep": 4, "Awake": 2, "Asleep": 1, "In Bed": 0}
    assert health.read(phone(sleep=[(a, b, codes[x]) for a, b, x in NIGHT]), tz)[0] == health.read(phone(sleep=NIGHT), tz)[0]
    early = [("2027-01-04T21:00:00-05:00", "2027-01-04T23:00:00-05:00", "Core")]
    assert list(health.read(phone(sleep=early), tz)[0]) == [d]            # before midnight still belongs to the next morning


@pytest.mark.parametrize("text, says", [
    ("hrv\n2027-01-05\n3799699475559243000", "cannot be right"), ("hrv\n2027-01-05", "do not split"), ("hrv\nsoon\n50", "not a date"),
    ("hrv\n2027-01-05\nhigh", "not a number"), ("sleep\n2027-01-05\n2027-01-05\nFlying", "not a stage")])
def test_says_what_it_cannot_read(text, says):
    found, _, problems = health.read(text + "\nsteps\n2027-01-05\n100", ZoneInfo("UTC"))
    assert says in next(iter(problems.values())) and list(found.values()) == [{"steps": 100}]


def test_a_cut_off_first_day_keeps_what_is_stored():
    a, b = date(2027, 1, 4), date(2027, 1, 5)
    old = {str(a): HealthDay(steps=9000), str(b): HealthDay(steps=10, hrv=50)}
    new = health.merge(old, {a: {"steps": 200}, b: {"steps": 8000}}, b)
    assert new == {str(a): HealthDay(steps=9000), str(b): HealthDay(steps=8000, hrv=50)}


def test_apple_health_fills_gaps_only():
    d = date(2027, 1, 5)
    rows = health.fill([Wellness(id=d, ctl=40, restingHR=48)], {str(d): HealthDay(hrv=50, resting_hr=55), "2027-01-06": HealthDay(hrv=51)})
    assert (rows[0].hrvSDNN, rows[0].restingHR, rows[0].ctl) == (50, 48, 40) and rows[1].hrvSDNN == 51


def test_the_phone_key_adds_health_data_and_nothing_else(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from workout_planner import service
    from workout_planner.models import Env, Login
    data = {}
    monkeypatch.setattr(health.state, "load", lambda a: data.get(a, State()))
    monkeypatch.setattr(health.state, "current", lambda a: data.get(a, State()))
    monkeypatch.setattr(health.state, "save", lambda a, s: data.update({a: s}))
    monkeypatch.setattr(health.state, "DATA", tmp_path)
    monkeypatch.setattr(health, "login", lambda a: Login(api_key="x") if a in ("i1", "i2") else Login())
    app = FastAPI()
    service.add_health(app)
    app.get("/api/view")(lambda: 1)
    app.add_middleware(service.Gate, env=Env(), attempts=service.Attempts())
    web, key = TestClient(app), health.new_key("i1")
    health.new_key("i2")
    send = lambda key, body, **k: web.post("/apple-health", json=body, headers={"Authorization": f"Bearer {key}"}, **k)
    good = {"data": phone(hrv=[(f"{date.today()}T00:01:00", 50)])}
    r = send(key, good)
    assert r.status_code == 200 and "hrv 1 days" in r.text and data["i1"].health and not data["i2"].health
    assert key not in str(data)
    assert send(key.replace("i1", "i2"), good).status_code == 401 and send("i9.x", good).status_code == 401 and send("", good).status_code == 401
    assert web.get("/api/view", headers={"Authorization": f"Bearer {key}"}).status_code == 401
    assert send(key, {"data": "hrv\nresting_hr"}).status_code == 422 and send(key, {"x": 1}).status_code == 422
    assert send(key, {"data": "x" * 2_100_000}).status_code == 413
    health.forget("i1")
    assert not data["i1"].health and send(key, good).status_code == 401


def test_one_line_per_sample_reads_the_same():
    tz = ZoneInfo("America/New_York")
    rows = "sleep\n" + "\n".join(" | ".join(n) for n in NIGHT) + "\nhrv\n2027-01-05T02:30:00-05:00 | 60.1 ms"
    assert health.read(rows, tz)[0] == health.read(phone(sleep=NIGHT, hrv=[("2027-01-05T02:30:00-05:00", "60.1")]), tz)[0]
    assert "needs 2 parts" in health.read("hrv\n2027-01-05 | 50 | 60", tz)[2]["hrv"]


def test_the_shortcut_file_holds_together():
    import plistlib
    made = plistlib.loads(shortcut.file("https://home.example:8443/apple-health"))
    acts = made["WFWorkflowActions"]
    name = lambda a: a["WFWorkflowActionIdentifier"].removeprefix("is.workflow.actions.")
    made_ids, loops = set(), 0
    def used(x):
        if isinstance(x, dict):
            if "OutputUUID" in x:
                yield x["OutputUUID"]
            for v in x.values():
                yield from used(v)
        elif isinstance(x, list):
            for v in x:
                yield from used(v)
    def texts(x):
        if isinstance(x, dict):
            if "attachmentsByRange" in x:
                yield x
            for v in x.values():
                yield from texts(v)
        elif isinstance(x, list):
            for v in x:
                yield from texts(v)
    for a in acts:
        p = a["WFWorkflowActionParameters"]
        assert set(used(p)) <= made_ids                                  # nothing is used before it exists
        made_ids |= {p["UUID"]} if "UUID" in p else set()
        loops += {0: 1, 2: -1}.get(p.get("WFControlFlowMode"), 0)
        assert 0 <= loops <= 1
        for t in texts(p):
            assert {f"{{{i}, 1}}" for i, c in enumerate(t["string"]) if c == shortcut.SLOT} == set(t["attachmentsByRange"])
    asks = made["WFWorkflowImportQuestions"]
    assert [name(acts[q["ActionIndex"]]) for q in asks] == ["gettext"] and acts[asks[0]["ActionIndex"]]["WFWorkflowActionParameters"]["CustomOutputName"] == "Planner key"
    kinds = [k[0] for g in shortcut.GROUPS for k in g]
    assert set(kinds) <= {*health.KINDS, "sleep"} and len(set(kinds)) == len(kinds)
    sent = [name(a) for a in acts]
    assert sent.count("downloadurl") == len(shortcut.GROUPS) + 1 and "openurl" not in sent


def test_daytime_hrv_goes_once_there_are_nights():
    tz, mon, tue = ZoneInfo("America/New_York"), date(2027, 1, 4), date(2027, 1, 5)
    samples = [("2027-01-04T15:00:00-05:00", 150), ("2027-01-05T02:30:00-05:00", 60), ("2027-01-05T15:00:00-05:00", 120)]
    before = health.merge({}, health.read(phone(hrv=samples), tz)[0], tue)
    assert before[str(mon)].hrv == 150 and before[str(tue)].hrv == 90
    found, counts, _ = health.read(phone(hrv=samples, sleep=NIGHT), tz)
    after = health.merge(before, found, tue)
    assert after[str(mon)].hrv is None and after[str(tue)].hrv == 60 and counts["hrv"] == 1


def test_a_dropped_kind_in_an_old_file_is_ignored():
    assert State(health={"2027-01-05": {"steps": 5, "dropped": None}}).health["2027-01-05"].steps == 5


# ---------- dashboard ----------

DAY = date(2027, 2, 1)
back = lambda values: {DAY - timedelta(n): v for n, v in enumerate(values)}
STEADY_HRV, STEADY_HR = [60, 65, 55] * 10, [50, 52, 48] * 10


def test_recovery_score_weighs_hrv_heart_and_sleep():
    score = lambda hrv, hr, slept: dashboard.recovery_score(DAY, back([hrv, *STEADY_HRV]), back([hr, *STEADY_HR]), {DAY: slept})
    assert score(60, 50, 480) == (68, ["HRV", "resting HR", "sleep"])            # an ordinary day with enough sleep is just green
    assert dashboard.recovery_state(score(60, 50, 480)[0]) == "good"
    assert dashboard.recovery_state(score(54, 53, 420)[0]) == "warn" and dashboard.recovery_state(score(45, 60, 240)[0]) == "bad"
    assert score(48, 50, 480)[0] < score(60, 54, 480)[0] < 68                    # HRV weighs most
    assert [dashboard.recovery_state(x) for x in (100, 67, 66, 34, 33, 0, None)] == ["good", "good", "warn", "warn", "bad", "bad", "idle"]


def test_recovery_score_says_what_it_lacks():
    few = back([60, 61, 62])
    score, parts = dashboard.recovery_score(DAY, few, back([50, *STEADY_HR]), {DAY: 480})
    assert parts == ["resting HR", "sleep"] and score == 76                      # (60 x 0.3 + 100 x 0.2) / 0.5
    ring = dashboard.recovery_ring(DAY, few, back([50, *STEADY_HR]), {DAY: 480})
    assert "2 so far" in ring.note
    assert dashboard.recovery_score(DAY, {}, {}, {DAY: 480})[0] is None
    assert dashboard.recovery_ring(DAY, {}, back([None, *STEADY_HR]), {}).note == "No reading for today yet"


def test_form_zones_and_strain():
    assert [dashboard.form_zone(x)[1] for x in (26, 25, 6, 5, -5, -6, -30, -31)] == [
        "Losing fitness", "Fresh", "Fresh", "Grey zone", "Grey zone", "Optimal training", "Optimal training", "High risk"]
    ring = dashboard.strain_ring
    assert [ring(x, 100, 40).state for x in (0, 50, 100, 130, 160)] == ["info", "info", "good", "warn", "bad"]
    assert [ring(x, 0, 40).state for x in (0, 30, 60)] == ["good", "warn", "bad"] and ring(500, 100, 40).share == 1


def test_warning_needs_both_signs():
    w = lambda hr, form: dashboard.warning(DAY, back([hr, *STEADY_HR]), form)
    assert w(56, -26) and not w(55, -26) and not w(56, -25) and not w(56, None)
    assert not dashboard.warning(DAY, back([60, 50]), -40)


def test_dashboard_from_the_data():
    rows = [Wellness(id=DAY - timedelta(n), ctl=40 - n / 7, atl=45, ctlLoad=50, restingHR=50 + n % 3, hrvSDNN=60 + n % 5, hrv=99 if n == 3 else None) for n in range(1, 60)]
    rows.append(Wellness(id=DAY, ctl=90, atl=90, ctlLoad=500))                   # today's row counts plans
    week = {DAY: LoadSummary(date=DAY, byCategory=[CategoryLoad(category="Run", training_load=70)])}
    run = RawActivity(id=1, type="Run", start_date_local=f"{DAY}T08:00:00", icu_hr_zone_times=[600, 300])
    d = dashboard.build(DAY, rows, {str(DAY - timedelta(1)): HealthDay(sleep=400, deep=60)}, 80, 60, 100, {DAY + timedelta(1): 0}, week, [], [run, run.model_copy(update={"icu_hr_zone_times": None})])
    assert len(d.days) == 90 and d.days[-1].day == DAY and d.days[-1].load == 60 and d.days[-1].fitness < 41
    assert d.days[-2].sleep == 400 and d.days[-4].hrv == 63 and d.days[0].fitness is None
    assert d.strain.value == "80" and d.recovery.state == "idle" and round(d.ramp.value, 1) == 1.3
    assert d.ahead[0].fatigue < d.days[-1].fatigue + 6 and [w.run for w in d.weeks if w.start == DAY] == [70]
    assert d.zones == [10, 5] and (d.zones_from, d.zones_of) == (1, 2)
    empty = dashboard.build(DAY, [], {}, 0, 0, 0, {}, {}, [], [])
    assert empty.form.value == "–" and empty.alert is None and empty.zones == []


# ---------- after a sync ----------

def real_app(today=date(2027, 1, 5), hr=45, atl=40, history=400, runs=250, trained=0, **state):
    """The real App on invented data, without the network."""
    from workout_planner.app import App
    app = App.__new__(App)
    monday = today - timedelta(today.weekday())
    app.state, app.cfg, app.today, app.monday, app.start, app.until = State(**state), CFG, today, monday, START, monday + timedelta(13)
    app.events, app.activities, app.gym, app.can_run = calendar(), [], [], True
    app.actual = {today: trained} if trained else {}
    app.speed, app.book, app.season = lib.Speed(SPEED), strength.LiftBook((), MINE), season()
    app.wellness = [Wellness(id=today - timedelta(n), ctl=40, atl=atl, restingHR=hr if n == 0 else 50 + n % 3) for n in range(35)]
    app.history, app.runs = ({monday - timedelta(7 * n): x for n in range(1, 5)} for x in (history, runs))
    app.weather, app.now, app.summary = {}, None, {}
    app.decide_rest()
    return app


def today_run(app):
    return next(s for s in app.current()[0] if s.day == app.today and s.workout.sport == "Run").workout


def test_recovered_makes_today_a_notch_harder(monkeypatch):
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    app = real_app()
    before = today_run(app)
    assert app.ready >= 67 and not app.signals
    said = app.step_up(actions.MINE)
    after = today_run(app)
    assert "harder" in said and before.load < after.load <= before.load * 1.3 and "Harder than planned" in after.description
    assert app.step_up(actions.MINE) == said and today_run(app).name == after.name          # a second sync adds nothing
    app.signals = ["you feel tired"]
    assert today_run(app).name == before.name                                               # tired since: as planned
    app.signals = []
    actions.as_planned(app)
    assert today_run(app).name == before.name and "as planned" in app.step_up(actions.MINE)


def test_when_nothing_is_made_harder():
    said = lambda **k: real_app(**k).step_up(actions.MINE)
    tue, done = date(2027, 1, 5), {"why": "", "about": ""}
    assert "recovery is" in said(hr=51)
    assert "training is done" in said(trained=40)
    assert "ill" in said(sick=[Illness(start=date(2026, 12, 20), end=date(2026, 12, 24))])
    assert "already made harder" in said(tuned={str(tue - timedelta(n)): {"key": f"k{n}", **done} for n in (2, 4)})
    full = real_app()
    full.room = lambda sessions: {"all": 50, "run": 0}
    assert "limit" in full.step_up(actions.MINE)
    assert "easy, next to a hard day" in said(today=date(2027, 1, 6)) or "nothing planned" in said(today=date(2027, 1, 6))
    assert "nothing planned" in said(today=date(2027, 1, 8))                                # the weekly rest day stays empty
    assert "easy week" in said(today=date(2027, 1, 26))                                     # the plan's recovery week
    assert "Nothing made harder" in said(feel={str(tue): "tired"})
    assert "rest day" in said(rests={str(tue): {"why": actions.MINE}})
    picked = next(s.key for s in real_app().chosen() if s.day == tue and s.workout.sport == "Run")
    assert "nothing planned" in said(choices={picked: {"pick": "easy-run"}})


def test_recovered_takes_back_an_automatic_rest_day():
    tue = date(2027, 1, 5)
    keys = [s.key for s in real_app().chosen() if s.day == tue]
    app = real_app(rests={str(tue): {"why": "form is -31% of fitness", "dropped": keys}})
    assert not [s for s in app.chosen() if s.day == tue]
    assert "no longer a rest day" in app.step_up(actions.MINE)
    assert [s.key for s in app.chosen() if s.day == tue] == keys and today_run(app).name == today_run(real_app()).name      # back, not harder too
    assert "no longer a rest day" in app.step_up(actions.MINE)
    tired = real_app(atl=54)
    tired.actual = {tue - timedelta(1): 60}
    tired.decide_rest()
    assert tired.state.rests and tired.new_rest == tue                                                     # while tired days still become rest days


def test_room_shrinks_with_what_is_planned():
    app = real_app()
    sessions, _ = app.current()
    room = app.room(sessions)
    app.history[app.monday] = 40
    assert app.room(sessions)["all"] == room["all"] - 40 and room["run"] <= 250 * CFG.guardrails.max_run_step * CFG.guardrails.load_tolerance


def test_a_low_recovery_score_is_a_sign_of_fatigue_once():
    t, g = date(2027, 2, 1), CFG.guardrails
    rows = [Wellness(id=t - timedelta(n), ctl=40, atl=40, restingHR=50) for n in range(30)]
    found = lambda rows, ready: [s.text for s in recovery.signals(rows, t, g, ready=ready)]
    assert found(rows, 20) == ["recovery 20%"] and not found(rows, 34) and not found(rows, None)
    high = [r.model_copy(update={"restingHR": 60}) if r.id > t - timedelta(3) else r for r in rows]
    assert len(found(high, 20)) == 1 and found(high, 20)[0].startswith("resting HR")


def test_every_harder_session_is_only_a_notch_harder():
    speed = lib.Speed(SPEED)
    made = [lib.quality_run(speed, k) for k in lib.QUALITY] + [lib.long_run(speed, 5), lib.long_run(speed, 18, 8), lib.easy_run(speed, 40), lib.easy_run(speed, 40, strides=6),
            lib.easy_run(speed, 40, hills=6), lib.ride(60), lib.ride(70, tempo=True), lib.vo2_ride(), lib.threshold_ride()]
    for w in made:
        h = lib.harder(w, speed)
        assert h and h.kind in (w.kind, "tempo_ride") and (w.load < h.load or "strides" in h.name) and w.load <= h.load <= w.load * 1.3, (w.name, w.load, h and h.name, h and h.load)
        assert h.name != w.name and h.minutes >= w.minutes, (w.name, h.name)
    assert lib.harder(lib.quality_run(speed, "vo2_4x4"), speed).name == "VO2 max 5 x 4 min"
    assert lib.harder(lib.quality_run(speed, "tempo_short"), speed).name == "Tempo 3 x 8 min"
    assert lib.harder(lib.mobility(), speed) is None and lib.harder(lib.rest_day(), speed) is None


def test_the_plan_is_checked_once_after_the_phone_is_done(monkeypatch):
    import time
    from workout_planner import service
    ran = []
    monkeypatch.setattr(service, "SETTLE", 0.1)
    monkeypatch.setattr(service, "check_now", ran.append)
    for _ in range(8):
        service.check_soon("i1")
    time.sleep(0.4)
    assert ran == ["i1"]


# ---------- evening check-in ----------

def test_the_evening_is_judged_against_the_morning():
    points = lambda how, morning, trained: getattr(recovery.felt(how, morning, trained, True)[0], "points", 0)
    assert points("tired", "normal", True) == 0                        # what training does
    assert points("tired", "normal", False) == 1 and points("tired", "fresh", False) == 2
    assert points("tired", "fresh", True) == 1 and points("tired", "tired", True) == 1
    assert points("tired", None, True) == 1                            # nothing to compare with
    assert all(points("exhausted", m, t) == 2 for m in (None, "fresh", "normal", "tired", "exhausted") for t in (True, False))
    assert points("normal", "exhausted", True) == 0 and points("fresh", "tired", True) == -1
    assert "normal after training" in recovery.felt("tired", "normal", True, True)[1]
    assert "Better" in recovery.felt("normal", "tired", True, True)[1]


def at(app, hour):
    from datetime import datetime
    app.clock = lambda: datetime(2027, 1, 5, hour)
    return app


def test_the_evening_decides_about_tomorrow(monkeypatch):
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    tue, wed = date(2027, 1, 5), date(2027, 1, 6)
    app = at(real_app(trained=40), 21)
    actions.feel(app, "normal")
    assert "normal after training" in actions.feel(app, "tired", evening=True) and not app.signals and not app.state.rests
    assert "full rest day" in actions.feel(app, "exhausted", evening=True)
    assert list(app.state.rests) == [str(wed)] and "after a normal morning" in app.state.rests[str(wed)].why
    actions.feel(app, "normal", evening=True)
    assert not app.state.rests and "today" in app.step_up(actions.MINE)
    idle = at(real_app(), 21)                                          # no training, and still two steps down
    actions.feel(idle, "fresh")
    actions.feel(idle, "tired", evening=True)
    assert list(idle.state.rests) == [str(wed)]
    actions.feel(idle, "normal")
    assert not idle.state.rests and idle.tired                         # one step down only makes it easier
    kept = at(real_app(rests={str(tue): {"why": "form is -31% of fitness"}}), 21)
    actions.feel(kept, "normal", evening=True)
    assert str(tue) in kept.state.rests                                # today's rest day is not undone at night
    with pytest.raises(actions.Refused):
        actions.feel(at(real_app(), 12), "tired", evening=True)


def test_last_night_counts_until_the_morning_check_in(monkeypatch):
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    mon = date(2027, 1, 4)
    app = at(real_app(evening={str(mon): "exhausted"}), 7)
    assert app.signals == ["you felt exhausted last night"] and "Nothing made harder" in app.step_up(actions.MINE)
    actions.feel(app, "fresh")
    assert not app.signals and "harder" in app.step_up(actions.MINE)
    late = at(real_app(), 1)                                           # after midnight it is still the day before
    actions.feel(late, "tired", evening=True)
    assert late.state.evening == {str(mon): "tired"} and late.signals == ["you felt tired last night"]


def test_form_near_zero_has_no_sign():
    assert [dashboard.form_ring(x).value for x in (-0.3, 0.3, -6.2, 4)] == ["0", "0", "-6", "+4"]


def test_reading_again_skips_the_kept_copy(monkeypatch):
    from workout_planner import service
    reads = []
    monkeypatch.setattr(service, "stamp", lambda athlete: 1)
    monkeypatch.setattr(service, "_cache", {})
    monkeypatch.setattr(service, "study_soon", lambda *a: None)
    monkeypatch.setattr(service, "Kept", lambda **k: type("Kept", (), k))
    monkeypatch.setattr(service, "read", lambda athlete, query: reads.append(1) or len(reads))
    assert [service.view("i1"), service.view("i1"), service.view("i1", -1)] == [1, 1, 2]


def test_a_harder_session_goes_when_the_morning_is_tired_but_not_at_night(monkeypatch):
    monkeypatch.setattr(actions, "finish", lambda app, m: m)
    app = at(real_app(), 8)
    planned = today_run(app).name
    actions.note_check(app.state, app.cfg, app.step_up(actions.MINE))
    harder = today_run(app).name
    at(app, 21)
    actions.feel(app, "tired", evening=True)
    assert today_run(app).name == harder != planned and app.state.checked
    app.state.evening = {}
    actions.feel(app, "tired")
    assert today_run(app).name == planned and not app.state.checked


# ---------- progress ----------

def recording(hr, speed, minutes=60, fade=0):
    """One sample a second; fade: beats more in the second half."""
    n = minutes * 60
    return {"time": list(range(n)), "heartrate": [hr + (fade if t >= (n + 600) / 2 else 0) for t in range(n)], "velocity_smooth": [speed] * n}


def test_only_easy_minutes_count():
    s = progress.steady(recording(150, 2.4), "Run", 3.0)
    assert s == {"minutes": 50, "hr": 150, "work": 2.4, "drift": 0}         # without the first ten minutes
    assert progress.steady(recording(170, 3.0), "Run", 3.0) is None          # at threshold: not easy
    assert progress.steady(recording(150, 2.4, minutes=20), "Run", 3.0) is None
    assert progress.steady(recording(150, 2.4, fade=15), "Run", 3.0)["drift"] == 10
    assert progress.steady(recording(150, 2.3), "Run", 3.0, hills=1.1)["work"] == 2.53
    assert progress.steady({}, "Ride", 200) is None


def easy(day, hr, work=2.4, rest=50, **k):
    from workout_planner.models import Steady
    return Steady(day=day, sport="Run", minutes=40, hr=hr, work=work, rest=rest, **k)


def test_a_slower_run_does_not_look_fitter():
    same = [progress.at_reference(easy(START, 50 + 100 * f, 2.4 * f), 2.4) for f in (0.8, 1, 1.1)]
    assert all(abs(x - 150) < 0.01 for x in same)


def test_the_heart_rate_trend_waits_for_enough_sessions():
    from workout_planner.models import Point
    history = [Point(day=START - timedelta(14 * n), value=3.0 - 0.02 * n) for n in range(12, -1, -1)]
    run = lambda sessions: progress.sport_progress("Run", START, history, 3.0, sessions)
    falling = [easy(START - timedelta(7 * n), 145 + n) for n in range(8)]
    few, many = run(falling[:5]), run(falling)
    assert few.easy_slope is None and "5 over 28 days" in few.easy_word and len(few.easy) == 5
    assert many.easy_slope < -4 and many.easy_state == "good" and many.easy_line[0] > many.easy_line[1]
    noisy = run([easy(START - timedelta(5 * n), hr) for n, hr in enumerate((128, 153, 151, 143, 145, 140))])
    assert noisy.easy_slope is None and not noisy.easy_line and "No clear trend" in noisy.easy_word
    assert many.state == "good" and many.change > 3 and many.best == many.now == 3.0
    assert progress.sport_progress("Ride", START, [], 200, []) is None


def test_race_outlook():
    from workout_planner.models import RaceDay
    half = lambda seconds: RaceDay(sport="Run", metres=21097, day=START + timedelta(90), name="Half", priority="B", seconds=seconds)
    see = lambda seconds, speed=3.0: progress.outlook([half(seconds)], speed, START)
    o = see(7200)
    assert o.best < o.likely < o.worst and o.days == 90 and abs(21097 / (o.need * 0.94) - 7200) < 1
    assert see(7600).state == "good" and see(7400).state == "info" and see(6600).state == "warn" and see(None).state == "idle"
    ride = RaceDay(sport="Ride", metres=100000, day=START, name="Ride", seconds=9000)
    assert progress.outlook([ride], 3.0, START) is None and progress.outlook([half(7200)], None, START) is None


def test_thresholds_from_intervals():
    from workout_planner.models import Curve
    good = {"end_date_local": "2026-12-30T00:00:00", "paceModels": [{"type": "CS", "criticalSpeed": 2.9, "r2": 0.999}]}
    poor = {"end_date_local": "2026-12-16T00:00:00", "paceModels": [{"type": "CS", "criticalSpeed": 2.9, "r2": 0.6}]}
    assert [p.value for p in progress.threshold_points([Curve(**good), Curve(**poor), Curve(end_date_local="2026-12-02T00:00:00")])] == [2.9]
    rows = [Wellness(id=START - timedelta(n), sportInfo=[{"type": "Ride", "eftp": 200 - n}]) for n in range(30)]
    assert [p.value for p in progress.eftp_points(rows)] == [172, 179, 186, 193, 200]
    windows = progress.threshold_windows(START)
    assert len(windows) == 27 and windows[-1] == (START - timedelta(90), START)


def test_status_dials():
    d = dashboard.build(START, [Wellness(id=START - timedelta(n), ctl=40 - n / 10, atl=45, ctlLoad=50) for n in range(60)], {}, 0, 0, 90, {}, {}, [], [])
    dials = {x.title: x for x in dashboard.dials(d, START, 90, {START: 46})}
    assert dials["Planned today"].word == "Big day" and dials["Fitness"].value == "39" and dials["VO2 max"].word == "First reading"
    empty = dashboard.build(START, [], {}, 0, 0, 0, {}, {}, [], [])
    assert [x.word for x in dashboard.dials(empty, START, 0, {})] == ["Rest day", "No target", "No data", "No data"]


# ---------- travel ----------

MON, SAT, SUN = date(2027, 1, 4), date(2027, 1, 9), date(2027, 1, 10)


def trip_app(today=MON, **state):
    app = real_app(today=today, **state)
    app.season = season()
    return app


def planned(app, first=MON, last=date(2027, 1, 17)):
    return {s.key: (s.day, s.workout.name) for s in app.chosen() if first <= s.day <= last}


def weekly(app):
    out = {}
    for s in app.chosen():
        out[s.day - timedelta(s.day.weekday())] = out.get(s.day - timedelta(s.day.weekday()), 0) + s.workout.load
    return out


def trip(start=SAT, end=SUN, **k):
    return TripForm(start=start, end=end, **k)


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(actions, "finish", lambda app, m: m)


def test_a_weekend_away_moves_the_long_run_to_friday(quiet):
    app, plain = trip_app(), trip_app()
    actions.save_trip(app, trip())
    after = app.chosen()
    assert not [s for s in after if SAT <= s.day <= SUN]
    assert [s.day for s in after if s.workout.kind == "long_run" and s.day >= MON][0] == date(2027, 1, 8)
    assert set(planner.check(after)) <= set(planner.check(plain.chosen()))
    assert all(load <= weekly(plain)[week] for week, load in weekly(app).items())


def test_trips_of_any_shape_keep_the_week_sound(quiet):
    plain = trip_app()
    base = [s for s in plain.base() if s.day < date(2027, 2, 1)]             # built once, as this tries 192 trips
    plain.base = lambda: [s.model_copy() for s in base]
    problems, loads = set(planner.check(plain.chosen())), weekly(plain)
    for first in range(1, 13):
        for length in (1, 2, 4, 9):
            for extra in ({}, {"run": True}, {"gym": True}, {"run": True, "gym": True, "flight": "long", "zones": 6}):
                app, form = copy(plain), trip(MON + timedelta(first), MON + timedelta(first + length - 1), **extra)
                app.state = State()
                actions.save_trip(app, form)
                after = app.chosen()
                assert set(planner.check(after)) <= problems, (form, set(planner.check(after)) - problems)
                assert all(load <= loads[week] for week, load in weekly(app).items()), form
                inside = [s for s in after if form.start <= s.day <= form.end]
                assert not [s for s in inside if s.workout.sport == "Ride"] and (form.run or form.gym or not inside)
                assert all(s.workout.minutes <= 45 and not s.workout.hard for s in inside if s.workout.sport == "Run" and s.day in (form.start, form.end))
                again = planned(app)
                actions._replan_trips(app)
                assert planned(app) == again                                 # a refresh does not reshuffle
                actions.cancel_trip(app, str(form.start))
                assert planned(app) == planned(plain), form


def test_only_long_flights_and_time_zones_add_easy_days():
    days = lambda **k: sorted(travel.eased(actions.Trip(start=SAT, end=date(2027, 1, 20), **k)))
    home = date(2027, 1, 20)
    assert days() == days(flight="short") == days(flight="short", zones=2) == []
    assert days(flight="long") == [SUN, home + timedelta(1)]
    assert days(flight="long", zones=6) == [SAT + timedelta(n) for n in range(1, 5)] + [home + timedelta(n) for n in range(1, 4)]
    short = travel.eased(actions.Trip(start=SAT, end=SUN, flight="long", zones=-8))
    assert sorted(short) == [SUN, SUN + timedelta(1)]                       # one night away is one day to get back


def test_nothing_hard_follows_a_long_flight(quiet):
    app = trip_app()
    actions.save_trip(app, trip(date(2027, 1, 10), date(2027, 1, 11), flight="long"))
    assert not [s for s in app.chosen() if s.day == date(2027, 1, 12) and s.workout.hard]
    assert "travel days stay easy" in real_app(trips=app.state.trips, today=date(2027, 1, 12)).step_up(actions.MINE)


def test_what_you_moved_by_hand_stays_unless_you_say_otherwise(quiet):
    long = next(s.key for s in trip_app().chosen() if s.day == SAT and s.workout.kind == "long_run")
    app = trip_app(moves={long: SUN})
    look = actions.preview_trip(app, trip())
    assert look.kept and look.mine and planned(app)[long][0] == SUN
    app = trip_app(moves={long: SUN})
    actions.save_trip(app, trip(), reset=True)
    assert planned(app)[long][0] == date(2027, 1, 8) and not app.state.moves


def test_a_trip_can_be_changed_and_is_checked(quiet):
    app, direct = trip_app(), trip_app()
    actions.save_trip(app, trip())
    actions.save_trip(app, trip(date(2027, 1, 7), SAT, run=True), replace=SAT)
    actions.save_trip(direct, trip(date(2027, 1, 7), SAT, run=True))
    assert planned(app) == planned(direct) and len(app.state.trips) == 1
    for form, said in ((trip(SUN, SAT), "before"), (trip(SAT, SUN), "already"), (trip(date(2027, 2, 1), date(2027, 3, 15)), "28 days"),
                       (trip(date(2027, 1, 1), date(2027, 1, 2)), "over")):
        with pytest.raises(actions.Refused, match=said):
            actions.save_trip(app, form)


def test_a_trip_beyond_the_plan_waits_for_its_week(quiet):
    app = trip_app()
    app.until = SUN
    actions.save_trip(app, trip(date(2027, 1, 16), date(2027, 1, 17)))
    assert not app.state.trips[0].solved
    app.until = date(2027, 1, 17)
    actions._replan_trips(app)
    assert app.state.trips[0].moved and not [s for s in app.chosen() if date(2027, 1, 16) <= s.day <= date(2027, 1, 17)]


def test_a_day_changed_on_the_calendar_is_taken_over():
    from workout_planner.app import adopt
    s = next(x for x in make() if x.day == SAT)
    made, event = pushed([s]), stored([s])[0]
    dragged = event.model_copy(update={"start_date_local": "2027-01-08T00:00:00"})
    state = State(pushed=made)
    adopt(state, [event], MON, SUN)
    assert not state.moves
    adopt(state, [dragged], MON, SUN)
    assert state.moves == {s.key: date(2027, 1, 8)} and state.pushed[s.key].stored.day == "2027-01-08"


def seen(day, hours, lat=None, lon=None):
    return Phone(day=day, offset=round(hours * 60), lat=lat, lon=lon, placed=day if lat is not None else None)


def test_the_phone_tells_jet_lag():
    home, abroad = seen(MON, -5), seen(date(2027, 1, 6), 1)
    one = travel.arrive(home, abroad, [])
    assert [(s.first, s.days, s.zones) for s in one] == [(date(2027, 1, 6), 4, 6)] and "6 time zones east" in travel.about(one[0])
    assert travel.arrive(home, seen(MON, -4), []) == [] == travel.arrive(home, seen(SAT, -7), [])            # summer time, two zones
    assert travel.arrive(home, seen(MON, 1), [])[0].first == date(2027, 1, 5)                               # both places on one day
    assert travel.arrive(abroad, seen(date(2027, 1, 7), 1), one) == one
    stop = travel.arrive(seen(date(2027, 1, 6), 3), seen(date(2027, 1, 6), 5.5), travel.arrive(home, seen(date(2027, 1, 6), 3), []))
    assert len(stop) == 2 - (stop[0].zones == 10.5) and stop[-1].zones == 10.5                               # a stop on the way is one journey
    back = travel.arrive(abroad, seen(date(2027, 1, 8), -5), one)
    assert [(s.first, s.days) for s in back] == [(date(2027, 1, 6), 2), (date(2027, 1, 8), 2)]                # two days there, two to get back
    assert travel.zones(-10 * 60, 13 * 60) == -1                                                            # across the date line


def test_a_long_journey_within_a_zone_is_one_easy_day():
    here = seen(MON, 1, 52.5, 13.4)
    assert [(s.days, s.zones) for s in travel.arrive(here, seen(date(2027, 1, 5), 1, -4.3, 15.3), [])] == [(1, 0)]
    assert travel.arrive(here, seen(date(2027, 1, 5), 1, 48.9, 2.4), []) == []


def test_location_in_what_the_phone_sends(tmp_path, monkeypatch):
    from workout_planner import state
    monkeypatch.setattr(state, "ATHLETES", tmp_path / "a.parquet")
    monkeypatch.setattr(state, "DATA", tmp_path)
    send = lambda text: health.receive("i1", text)
    assert send("hrv\n2027-01-04T07:00:00-05:00 | 50")[1] and state.load("i1").phone.offset == -300
    said, ok = send("location\n2027-01-04T08:00:00+01:00 | 48.8566 | 2,3522")
    s = state.load("i1")
    assert ok and "location" in said and (s.phone.lat, s.phone.lon, s.phone.offset) == (48.9, 2.4, 60) and s.shifts[0].zones == 6
    send("hrv\n2027-01-04T09:00:00+01:00 | 50")
    assert state.load("i1").phone.lat == 48.9 and len(state.load("i1").shifts) == 1
    said, ok = send("location\nParis")
    assert not ok and "location" in state.load("i1").health_problems
    health.forget("i1")
    assert state.load("i1").phone is None and not state.load("i1").shifts


def test_jet_lag_eases_training_until_you_say_you_are_fine(quiet):
    tue = date(2027, 1, 12)
    plain = {s.day for s in real_app(today=tue).chosen() if s.workout.hard}
    app = real_app(today=tue, shifts=[{"first": tue, "days": 4, "zones": 6, "home": -300}])
    assert tue in plain and not [s for s in app.chosen() if s.workout.hard and tue <= s.day < tue + timedelta(4)]
    actions.adjusted(app)
    assert {s.day for s in app.chosen() if s.workout.hard} == plain
    with pytest.raises(actions.Refused):
        actions.adjusted(app)


def test_the_phone_sends_to_the_name_it_can_always_reach():
    from workout_planner.config import load_config
    web = lambda **k: load_config().web.model_copy(update={"domain": "", "public": "", "https_port": 8443} | k)
    assert health.address(web(domain="home.example", public="plan.example"), "http://x/") == "https://plan.example/apple-health"
    assert health.address(web(domain="home.example"), "http://x/") == "https://home.example:8443/apple-health"
    assert health.address(web(), "http://x:8090/") == "http://x:8090/apple-health"


def test_wrong_phone_keys_lock_out_only_their_own_sender(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    from workout_planner import service
    from workout_planner.models import Env
    monkeypatch.setattr(health, "whose", lambda h: "i1" if h == "Bearer good" else None)
    monkeypatch.setattr(health, "receive", lambda a, t, sender: ("saved", True))
    monkeypatch.setattr(service, "check_soon", lambda a: None)
    app = FastAPI()
    service.add_health(app)
    app.add_middleware(service.Gate, env=Env(), attempts=service.Attempts())
    web = TestClient(ProxyHeadersMiddleware(app, "127.0.0.1"), client=("127.0.0.1", 1))      # as through the tunnel
    send = lambda key, sender: web.post("/apple-health", json={"data": "x"}, headers={"Authorization": f"Bearer {key}", "X-Forwarded-For": sender}).status_code
    assert [send("bad", f"9.9.9.{i}, 1.1.1.1") for i in range(10)] == [401] * 10                 # an invented first address does not help
    assert send("good", "1.1.1.1") == 429 and send("good", "2.2.2.2") == 200


def test_lockout_counts_networks_and_stays_small():
    from workout_planner.service import Attempts
    a = Attempts(senders=100)
    for i in range(10):
        a.failed(f"2001:db8:0:1::{i:x}")
    assert a.blocked("2001:db8:0:1:ffff::1") and not a.blocked("2001:db8:0:2::1")
    for i in range(10):
        a.failed("::ffff:1.2.3.4")
    assert a.blocked("1.2.3.4") and not a.blocked("1.2.3.5")
    for i in range(1000):
        a.failed(f"10.0.{i // 250}.{i % 250}")
    assert len(a.wrong) == 100
    a.failed("not an address\nfake log line")


def test_impossible_dates_are_refused_in_words():
    tz = ZoneInfo("America/New_York")
    for bad in ("2027-13-01T00:00:00Z", "0001-01-01T00:00:00+14:00", "9999-12-31T23:00:00Z", "2027-01-01T00:00:00+23:59", "2027-02-30T00:00:00-05:00"):
        text, seen, *_ = health.whereabouts(f"hrv\n{bad}\n50", tz)
        assert seen is None and (bad.endswith("+23:59") or "hrv" in health.read(text, tz)[2])


INJECTIONS = ("'; DROP TABLE athletes; --", "' OR '1'='1", "<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "$(touch /tmp/owned)", "`id`", "{{7*7}}", "${7*7}",
              "../../etc/passwd", "%2e%2e%2f", "\x00", "a\r\nSet-Cookie: x=1", "=cmd|' /C calc'!A0", "javascript:alert(1)")


def test_injected_text_is_only_ever_text(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from workout_planner import service, state
    from workout_planner.models import Env, Login
    monkeypatch.setattr(state, "DATA", tmp_path)
    monkeypatch.setattr(state, "ATHLETES", tmp_path / "athletes.parquet")
    monkeypatch.setattr(health, "login", lambda a: Login(api_key="x") if a == "i1" else Login())
    monkeypatch.setattr(service, "check_soon", lambda a: None)
    key = health.new_key("i1")
    app = FastAPI()
    service.add_health(app)
    app.add_middleware(service.Gate, env=Env(), attempts=service.Attempts(most=10_000))
    web = TestClient(app)
    for bad in INJECTIONS:
        assert state.load(bad).health_key is None                                       # as an athlete in the query
        assert health.whose(f"Bearer {bad}.x") is None and health.whose(f"Bearer i1.{bad}") is None
        r = web.post("/apple-health", content=f"hrv\n{date.today()}T01:00:00Z\n{bad}\nsteps\n{bad}\n5\n{bad}\n".encode(), headers={"Authorization": f"Bearer {key}"})
        assert r.status_code == 422 and r.headers["content-type"].startswith("text/plain") and "set-cookie" not in r.headers
        page = service.screen(service.LOGIN, bad).body.decode()
        assert "<script>alert" not in page and "<img src=x" not in page
    assert state.athletes() == ["i1"] and not state.load("i1").health and {p.suffix for p in tmp_path.iterdir()} <= {".parquet", ".lock"}


def test_a_stolen_key_cannot_rewrite_the_past_and_shows(monkeypatch):
    today = date(2027, 1, 5)
    old = {str(today - timedelta(60)): HealthDay(hrv=50), str(today - timedelta(3)): HealthDay(hrv=50)}
    out = health.merge(old, {today - timedelta(70): {"hrv": 1}, today - timedelta(60): {"hrv": 9, "steps": 7}, today - timedelta(3): {"hrv": 9}}, today)
    assert out[str(today - timedelta(60))].hrv == 50 and out[str(today - timedelta(60))].steps == 7 and out[str(today - timedelta(3))].hrv == 9
    kept = {"i1": State()}
    monkeypatch.setattr(health.state, "load", lambda a: kept[a])
    monkeypatch.setattr(health.state, "save", lambda a, s: kept.update({a: s}))
    for sender in ("1.1.1.1", "1.1.1.1", "2.2.2.2"):
        health.receive("i1", "nonsense", sender)
    assert [(x.sender, x.times, x.saved) for x in kept["i1"].syncs] == [("1.1.1.1", 2, False), ("2.2.2.2", 1, False)]
    health.receive("i1", f"hrv\n{date.today()}T00:01:00\n50", "1.1.1.1")
    assert kept["i1"].syncs[-1].sender == "1.1.1.1" and kept["i1"].syncs[-1].saved


def test_known_problems_in_packages_are_told(monkeypatch):
    from types import SimpleNamespace as N
    from workout_planner import advisories
    reply = lambda bad: lambda url, json, timeout: N(raise_for_status=lambda: None, json=lambda: {"results": [{"vulns": [1]} if i == 0 and bad else {} for i in range(len(json["queries"]))]})
    monkeypatch.setattr(advisories.requests, "post", reply(True))
    assert len(advisories.check()) == 1 and advisories.summary()[1]
    monkeypatch.setattr(advisories.requests, "post", reply(False))
    assert advisories.check() == [] and not advisories.summary()[1]
