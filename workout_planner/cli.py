import argparse
import sys
from datetime import timedelta

from . import actions as do
from . import library as lib
from . import planner, recovery, strength
from .app import App
from .config import default_athlete
from .models import TripForm
from .state import locked


def report(out):
    if out.message:
        print(out.message)
    for label, items in (("adjusted:", out.notes), ("warning:", out.warnings), ("left alone:", out.kept)):
        for x in items:
            print(label, x)
    c = out.counts
    print(f"{c.create} created, {c.update} updated, {c.remove} removed, {c.same} unchanged" if out.written else
          f"Dry run, nothing was written: {c.create} to create, {c.update} to update, {c.remove} to remove, {c.same} unchanged")
    for p in out.problems:
        print("PROBLEM:", p)
    return 1 if out.problems else 0


def show(sessions):
    for s in sessions:
        w = s.workout
        dist = f"{w.km / 1.609:.1f} mi" if w.km else ""
        print(f"{s.day:%a %b %d} {'*' if s.chosen else ' '} {s.slot:9} {w.name:50} {w.minutes:4} min {dist:>8}  load {w.load}")


def cmd_today(app, a):
    day, v = do.parse_day(a.date, app.today), do.view(app)
    print(v.place)
    for w in v.weather:
        if w.day in (day, day + timedelta(1)):
            print(f"{w.day}  {w.low} to {w.high} C, rain chance {w.rain}%  |  run: {w.run}  |  ride: {w.ride}")
    print("\nPlanned:")
    show([s for s in app.current()[0] if s.day == day])
    for n in v.notes:
        print("adjusted:", n)
    print("\nInstead, any of these: ./wp swap", a.date, "CHOICE")
    for k, (about, _) in lib.POOL.items():
        w = planner.pick(k, day, app.speed, app.book, app.season.stage(day))
        print(f"  {k:19} {about:75} {w.minutes:4} min  load {w.load}")


def cmd_status(app, a):
    v = do.view(app)
    print(v.today, *([f" fitness {v.fitness:.1f}  fatigue {v.fatigue:.1f}  form {v.form:+.1f}"] if v.form is not None else []))
    if v.vo2max:
        print(f"VO2 max {v.vo2max:.1f}")
    show([s for s in app.current()[0] if app.today <= s.day <= app.today + timedelta(7)])
    for n in v.notes:
        print("adjusted:", n)


def cmd_plan(app, a):
    sessions, _ = app.current()
    chosen = sessions if a.all else app.window(sessions)
    show(chosen)
    if a.details:
        for s in chosen:
            print(f"\n=== {s.day:%a %b %d} | {s.workout.name}\n{s.workout.description}")
    for p in planner.check(sessions):
        print("warning:", p)


def cmd_evaluate(app, a):
    print("week        phase     target  planned   diff   run mi  long mi  run h  ride h  gym h  mob h  total h")
    for r in do.weeks(app):
        print(f"{r.week}  {r.phase:6} {'R' if r.recovery else ' '} {r.target:6} {r.planned:8} "
              f"{100 * (r.planned / r.target - 1):+6.0f}% {r.run_miles:7.1f} {r.long_miles:8.1f} {r.run_h:6.1f} "
              f"{r.ride_h:7.1f} {r.gym_h:6.1f} {r.mobility_h:6.1f} {r.total_h:8.1f}")


def indoor(a):
    return True if a.indoor else False if a.outdoor else None


def cmd_gym(app, a):
    day = do._happened(app, a.date)
    which = a.session or do.gym_session_on(app, day)
    if not which:
        raise do.Refused("No gym session that day. Add --session push, pull or legs.")
    print(f"{strength.SESSIONS[which].name}, {day}. Type sets like 135x8 135x7 @8, or press Enter to skip.")
    todo, entries = do.gym_form(app, day, which), {}
    while todo:
        print("\n" + todo[0].text)
        try:
            tokens = input("  you did: ").split()
            if tokens:
                entries[todo[0].exercise] = do.parse_sets(tokens)
            todo.pop(0)
        except ValueError as e:
            print(" ", e)
        except EOFError:
            break
    print()
    with locked(app.athlete):   # not held while waiting for typing, or the web page would hang
        return report(do.gym(App(app.athlete), day, entries, which))


def cmd_trip(app, a):
    form = do.checked(TripForm, start=do.parse_day(a.start, app.today), end=do.parse_day(a.end, app.today), run=a.run, gym=a.gym, flight=a.flight, zones=a.zones)
    replace = next((t.start for t in app.state.trips if t.start == form.start), None)
    if not a.show:
        return report(do.save_trip(app, form, replace, a.reset))
    for name, lines in do.preview_trip(app, form, replace, a.reset):
        if lines and name != "later":
            print(f"{name.replace('_', ' ').capitalize()}:", *lines, sep="\n  ")


def cmd_lifts(app, a):
    v = do.view(app)
    print(f"Current block: {v.stage}. {v.stage_about}")
    for which, session in strength.SESSIONS.items():
        print(f"\n{session.name}")
        for ex in strength.exercises(which, app.today):
            last = app.book.before(ex)
            did = " ".join(f"{w:g}x{r}" for w, r in last[-1].pairs) + f" on {last[-1].date}" if last else "nothing logged"
            print(f"  {ex:15} {v.lifts[ex].next}\n{'':18}last: {did}")


def cmd_blocks(app, a):
    seen = None
    for week, row in app.season.program.items():
        if row.stage != seen:
            seen = row.stage
            x = strength.STAGES[seen]
            print(f"from {week}  {seen:9} main lifts {x.sets} x {x.reps} at {x.share:.0%} of max. {x.purpose}")


def cmd_next(app, a):
    code = report(do.next_week(app))
    show([s for s in app.window(app.current()[0]) if s.day > app.monday + timedelta(6)])
    return code


def main(argv=None):
    p = argparse.ArgumentParser(prog="wp", description="Training planner for Intervals.icu")
    p.add_argument("--athlete", help="Intervals.icu athlete ID, when several people use this planner")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def command(name, fn, help, *args):
        c = sub.add_parser(name, help=help)
        for flags, kw in args:
            c.add_argument(*flags, **kw)
        c.set_defaults(fn=fn)

    acts = lambda fn: lambda app, a: report(fn(app, a))
    day = (("date",), {"help": "today, tomorrow, sat or YYYY-MM-DD"})
    maybe = (("date",), {"nargs": "?", "default": "today"})
    on = (("--date",), {"default": "today"})
    slot = (("--slot",), {"help": "run, ride, gym or mobility"})
    flag = lambda name, help="": ((name,), {"action": "store_true", "help": help})
    size = [(("--minutes",), {"type": int}), (("--miles",), {"type": float}), flag("--indoor"), flag("--outdoor")]
    to = (("to",), {"help": "the other day"})
    command("today", cmd_today, "weather, today's plan and everything you could do instead", maybe)
    command("swap", acts(lambda app, a: do.swap(app, a.date, a.choice, a.slot, a.minutes, a.miles, indoor(a))),
            "do something else that day ('original' undoes it)", day, (("choice",), {"choices": [*lib.POOL, "original"]}), slot, *size)
    command("add", acts(lambda app, a: do.add(app, a.date, a.choice, a.minutes, a.miles, indoor(a))), "add a session",
            day, (("choice",), {"choices": list(lib.POOL)}), *size)
    command("fatigue-test", acts(lambda app, a: do.fatigue_test(app, a.date, a.slot, not a.off)),
            "add the 3 min submaximal fatigue test to a planned run or ride", day, slot, flag("--off", "take it out again"))
    command("switch", acts(lambda app, a: do.switch(app, a.date, a.to, a.force)), "exchange two whole days", day, to, flag("--force"))
    command("move", acts(lambda app, a: do.move(app, a.date, a.to, a.slot, a.force)), "move one session", day, to, slot, flag("--force"))
    command("skip", acts(lambda app, a: do.skip(app, a.date, a.slot)), "drop a session", day, slot)
    command("trip", cmd_trip, "days away: what matters most moves, the rest is left out", (("start",), {"help": "first day away"}), (("end",), {"help": "last day away"}),
            flag("--run", "you can run there"), flag("--gym", "you can use a gym there"),
            (("--flight",), {"choices": ("short", "long"), "help": "long: 3 hours or more"}),
            (("--zones",), {"type": int, "default": 0, "help": "hours the clock there is ahead; negative is behind"}),
            flag("--reset", "re-plan what you moved by hand that week too"), flag("--show", "only show what would change"))
    command("cancel-trip", acts(lambda app, a: do.cancel_trip(app, a.start)), "put back what a trip moved", (("start",), {"help": "its first day"}))
    command("adjusted", acts(lambda app, a: do.adjusted(app)), "no more easy days after the phone changed time zones")
    command("feel", acts(lambda app, a: do.feel(app, a.how, a.evening)), "how you feel today; decides whether you need a full rest day",
            (("how",), {"choices": list(recovery.FEEL)}), flag("--evening", "at the end of the day, compared with this morning"))
    command("rest-day", acts(lambda app, a: do.rest_day(app, a.date)), "clear a whole day", day)
    command("train-anyway", acts(lambda app, a: do.train_anyway(app, a.date)), "undo a rest day", day)
    command("check", acts(lambda app, a: do.check_plan(app)), "what runs after each Health sync: ease off or rest if tired, do more if recovered")
    command("as-planned", acts(lambda app, a: do.as_planned(app, a.date)), "take back a session that was made harder", day)
    command("refresh", acts(lambda app, a: do.refresh(app)), "re-plan the rest of the week from what you actually did")
    command("next", cmd_next, "generate the following week")
    command("start-over", acts(lambda app, a: do.start_over(app)), "delete all upcoming planned workouts and generate this week again")
    command("log", acts(lambda app, a: do.log(app, a.sport, a.minutes, a.rpe, a.date, a.tracked)), "record an unplanned session",
            (("sport",), {}), (("minutes",), {"type": int}), (("rpe",), {"type": int, "help": "1-10"}), on,
            flag("--tracked", "Intervals.icu already shows a load for it"))
    command("sick", acts(lambda app, a: do.sick(app, a.date, a.until, a.fever, a.note)), "mark yourself ill",
            (("--date",), {"default": "today", "help": "first day of symptoms"}),
            (("--until",), {"help": "last day, if it is over"}), flag("--fever"), (("--note",), {"default": ""}))
    command("well", acts(lambda app, a: do.well(app, a.date)), "last day of symptoms", maybe)
    command("gym", cmd_gym, "fill in a gym session set by set", maybe, (("--session",), {"choices": do.GYM}))
    command("lift", acts(lambda app, a: do.gym(app, a.date, {a.exercise: do.parse_sets(a.sets)})),
            "log one exercise: wp lift bench 130x8 130x8 @8",
            (("exercise",), {"choices": do.EXERCISES}), (("sets",), {"nargs": "+"}), on)
    command("unlog", acts(lambda app, a: do.unlog(app, a.date)), "remove the gym and sport logs of a day", maybe)
    command("lifts", cmd_lifts, "current weights and last results")
    command("blocks", cmd_blocks, "how the gym work changes through the plan")
    command("status", cmd_status, "fitness and the next 7 days")
    command("plan", cmd_plan, "the published schedule", flag("--all"), flag("--details"))
    command("evaluate", cmd_evaluate, "weekly targets against planned volume")
    command("location", acts(lambda app, a: do.location(app, " ".join(a.place))), "where to check the weather", (("place",), {"nargs": "+"}))
    command("push", acts(lambda app, a: do.upload(app) if a.yes else do.push(app, False)), "show changes; --yes writes them", flag("--yes"))
    a = p.parse_args(argv)
    try:
        who = a.athlete or default_athlete()
        if a.fn is cmd_gym:
            return cmd_gym(App(who), a)
        with locked(who):
            return a.fn(App(who), a) or 0
    except (RuntimeError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
