"""Push / pull / legs sessions whose weights follow the athlete's own log.

Main lifts use a percentage of estimated 1-rep max. Everything else uses double progression:
add reps until every set reaches the top of the range, then add weight.
"""
from collections import Counter
from datetime import date

from .models import Accessory, GymSession, GymStage, LiftGoal

MAIN = {"bench": "Barbell bench press", "deadlift": "Deadlift", "squat": "Back or goblet squat"}


def _acc(label, sets, lo, hi, start, inc, unit="", hold=False):
    return Accessory(label=label, sets=sets, lo=lo, hi=hi, start=start, inc=inc, unit=unit, hold=hold)


# What each group trains. Everything here can be logged; SESSIONS below picks from it.
GROUPS = {
    "push": {
        "ohp": _acc("Standing overhead press", 3, 6, 10, None, 5),
        "incline_press": _acc("Incline dumbbell press", 2, 8, 12, None, 5, "each hand"),
        "pec_fly": _acc("Pec fly machine", 2, 10, 15, None, 10),
        "pushdown": _acc("Triceps push-down", 2, 10, 15, None, 5),
        "skullcrusher": _acc("Skull crusher", 2, 10, 12, None, 5),
        "lateral_raise": _acc("Side deltoid raise", 3, 10, 15, None, 2.5, "each hand"),
        "db_bench": _acc("Flat dumbbell press", 2, 8, 12, None, 5, "each hand"),
        "db_shoulder_press": _acc("Seated dumbbell shoulder press", 3, 8, 12, None, 5, "each hand"),
        "incline_bench": _acc("Incline barbell press", 3, 6, 10, None, 5),
        "chest_press": _acc("Chest press machine", 2, 8, 12, None, 10),
        "cable_fly": _acc("Cable fly", 2, 10, 15, None, 5, "each side"),
        "dip": _acc("Dip", 2, 6, 10, 0, 5),
        "pushup": _acc("Push-up", 2, 10, 20, 0, 5),
        "landmine_press": _acc("Half-kneeling landmine press", 2, 8, 12, None, 5, "per side"),
        "arnold_press": _acc("Arnold press", 2, 8, 12, None, 5, "each hand"),
        "overhead_extension": _acc("Overhead cable triceps extension", 2, 10, 15, None, 5),
        "close_grip_bench": _acc("Close-grip bench press", 2, 6, 10, None, 5),
        "cable_lateral": _acc("Cable side raise", 3, 10, 15, None, 2.5, "each side"),
    },
    "pull": {
        "pullup": _acc("Wide pull-up", 3, 5, 8, 0, 5),
        "row": _acc("Row", 3, 8, 12, None, 5, "each side"),
        "pulldown": _acc("Lat pull-down", 2, 8, 12, None, 10),
        "face_pull": _acc("Face pull", 2, 12, 20, None, 5),
        "curl": _acc("Biceps curl", 2, 8, 12, None, 2.5, "each hand"),
        "hammer_curl": _acc("Hammer curl", 2, 8, 12, None, 2.5, "each hand"),
        "chinup": _acc("Chin-up", 3, 5, 8, 0, 5),
        "cable_row": _acc("Seated cable row", 3, 8, 12, None, 10),
        "chest_row": _acc("Chest-supported row", 3, 8, 12, None, 5, "each hand"),
        "barbell_row": _acc("Barbell row", 3, 6, 10, None, 5),
        "straight_arm_pulldown": _acc("Straight-arm pull-down", 2, 10, 15, None, 5),
        "rear_fly": _acc("Rear deltoid fly", 2, 12, 20, None, 2.5, "each hand"),
        "incline_curl": _acc("Incline dumbbell curl", 2, 8, 12, None, 2.5, "each hand"),
        "ez_curl": _acc("EZ-bar curl", 2, 8, 12, None, 5),
        "shrug": _acc("Shrug", 2, 8, 12, None, 5, "each hand"),
        "farmer_carry": _acc("Farmer carry", 2, 30, 45, None, 5, "each hand", hold=True),
    },
    "legs": {
        "split_squat": _acc("Rear-foot-elevated split squat", 2, 8, 12, None, 5, "each hand, per leg"),
        "ham_curl": _acc("Hamstring curl", 2, 8, 12, None, 10),
        "calf_raise": _acc("Standing calf raise", 3, 10, 15, None, 10),
        "soleus_raise": _acc("Seated (bent-knee) calf raise", 3, 12, 20, None, 10),
        "pogo": _acc("Pogo hops, quick with stiff ankles", 2, 20, 30, 0, 0),
        "box_jump": _acc("Box jump, step down", 3, 3, 5, 0, 0),
        "step_up": _acc("Dumbbell step-up", 2, 8, 12, None, 5, "each hand, per leg"),
        "reverse_lunge": _acc("Reverse lunge", 2, 8, 12, None, 5, "each hand, per leg"),
        "walking_lunge": _acc("Walking lunge", 2, 8, 12, None, 5, "each hand, per leg"),
        "front_squat": _acc("Front squat", 3, 5, 8, None, 5),
        "leg_press": _acc("Leg press", 3, 8, 12, None, 10),
        "leg_extension": _acc("Leg extension", 2, 10, 15, None, 10),
        "rdl": _acc("Romanian deadlift", 3, 6, 10, None, 10),
        "single_leg_rdl": _acc("Single-leg Romanian deadlift", 2, 8, 12, None, 5, "each hand, per leg"),
        "hip_thrust": _acc("Hip thrust", 2, 8, 12, None, 10),
        "hip_abduction": _acc("Hip abduction, cable or machine", 2, 12, 15, None, 5, "per leg"),
        "tibialis_raise": _acc("Tibialis raise", 2, 15, 25, 0, 5),
    },
    "core": {
        "plate_rotation": _acc("Half-kneeling plate rotation", 2, 8, 12, None, 10, "per side"),
        "leg_raise": _acc("Hanging leg raise", 3, 8, 15, 0, 5),
        "pallof_press": _acc("Pallof press", 2, 10, 12, None, 5, "per side"),
        "dead_bug": _acc("Dead bug", 3, 8, 12, 0, 0),
        "cable_crunch": _acc("Cable crunch", 2, 10, 15, None, 5),
        "ab_wheel": _acc("Ab wheel roll-out", 2, 6, 12, 0, 0),
        "back_extension": _acc("Back extension", 2, 10, 15, 0, 10),
        "plank": _acc("Front plank", 2, 40, 60, 0, 5, hold=True),
        "side_plank": _acc("Side plank, each side", 2, 30, 45, 0, 5, hold=True),
        "copenhagen": _acc("Copenhagen side plank, each side", 2, 15, 30, 0, 0, hold=True),
    },
}
ACC = {ex: a for group in GROUPS.values() for ex, a in group.items()}
GROUP = {"bench": "push", "deadlift": "pull", "squat": "legs", **{ex: name for name, group in GROUPS.items() for ex in group}}

STAGES = {name: GymStage(sets=sets, reps=reps, share=share, change=change, purpose=purpose) for name, sets, reps, share, change, purpose in (
    ("volume", 3, 8, 0.72, 0, "Build muscle and technique: moderate weight, more reps."),
    ("strength", 4, 6, 0.77, 0, "Turn it into strength: heavier, fewer reps."),
    ("heavy", 4, 4, 0.83, 0, "Peak strength while running quality rises. Long rests, no grinding."),
    ("maintain", 2, 5, 0.80, -1, "Hold strength with little fatigue while long runs peak."),
    ("recovery", 2, 6, 0.65, -1, "Easy week: same movements, clearly lighter."),
    ("taper", 2, 5, 0.65, -1, "Keep the movement, arrive fresh."))}

# reps completed on every set -> share of max that the blocks above prescribe for it
REP_SHARE = [(8, 0.72), (6, 0.77), (5, 0.80), (4, 0.83)]

# One place per movement. Where several exercises share it they take turns, four weeks each: long enough to see a lift progress, with
# a fresh angle after it. The main lifts and the calf work stay. Legs open with jumps: heavy lifting together with jumping improved
# runners' economy more than either alone (Llanos-Lagos 2024).
SESSIONS = {
    "push": GymSession(name="Gym: push + core", minutes=55, exercises=(
        ("bench",), ("ohp", "db_shoulder_press"), ("incline_press", "dip", "db_bench"), ("pec_fly", "cable_fly"),
        ("pushdown", "overhead_extension"), ("skullcrusher", "close_grip_bench"), ("lateral_raise", "cable_lateral"),
        ("plate_rotation", "pallof_press"))),
    "pull": GymSession(name="Gym: pull + deadlift", minutes=55, exercises=(
        ("pullup", "chinup"), ("deadlift",), ("row", "cable_row", "chest_row"), ("pulldown", "straight_arm_pulldown"),
        ("face_pull", "rear_fly"), ("curl", "incline_curl"), ("hammer_curl", "farmer_carry"), ("leg_raise", "dead_bug", "ab_wheel"))),
    "legs": GymSession(name="Gym: runner's legs", minutes=40, exercises=(
        ("pogo", "box_jump"), ("squat",), ("split_squat", "step_up", "reverse_lunge"), ("ham_curl", "hip_thrust", "single_leg_rdl"),
        ("calf_raise",), ("soleus_raise",), ("hip_abduction", "copenhagen"))),
}
FIRST_BLOCK = date(2024, 3, 25)                 # a Monday; the blocks count from here


def exercises(which, day):
    """The session's exercises in the four-week block that holds the day."""
    block = (day - FIRST_BLOCK).days // 28
    return [turn[block % len(turn)] for turn in SESSIONS[which].exercises]


def kind_of(done):
    """push, pull or legs, by what most of the exercises train; None if it was only core work."""
    votes = Counter(GROUP[ex] for ex in done if GROUP[ex] != "core")
    return votes.most_common(1)[0][0] if votes else None


NOTES = {
    "push": "Pair push-downs with skull crushers, and side raises with rotations, to save time.",
    "pull": "Deadlift second, while fresh. Stop every set with clean form left.",
    "legs": "Jumps come first, while fresh: land softly, stop before they get slow. Calf and soleus work protects you as mileage rises: slow lowering, full range. Finish with side plank 2 x 40 s per side.",
}


def e1rm(weight, reps, rpe=None):
    """Epley, counting reps left in reserve when RPE is given."""
    reps += (10 - rpe) if rpe else 0
    return weight if reps <= 1 else weight * (1 + min(reps, 12) / 30)


class LiftBook:
    """The athlete's results. known: starting points from before the log, max for main lifts and weight for the others."""

    def __init__(self, log=(), known=None, how="Record it on the Gym tab"):
        self.known, self.how = known or {}, how
        self.log = sorted(log, key=lambda x: x.date)

    def before(self, ex, day=None):
        return [x for x in self.log if x.exercise == ex and (day is None or x.date < day)]

    def max(self, ex, day=None):
        best = self.known.get(ex)
        for entry in self.before(ex, day):
            rpe = entry.rpe
            est = max(e1rm(w, r, rpe) for w, r in entry.pairs)
            top = max(w for w, _ in entry.pairs)
            reps = [r for w, r in entry.pairs if w == top]
            share = next((p for n, p in REP_SHARE if min(reps) >= n), None)
            if len(reps) >= 2 and share and (rpe or 8) <= 8:
                est = max(est, (top + 5) / share)      # every set completed: earn 5 lb
            if best is None:
                best = est
            elif rpe and rpe >= 9:
                best = min(est, best * 1.05)           # a true hard effort may lower the estimate
            else:
                best = max(best, min(est, best * 1.05))   # light sets never do; no jump above 5%
        return best

    def accessory(self, ex, day=None):
        a, weight = ACC[ex], self.known.get(ex, ACC[ex].start)
        for entry in self.before(ex, day):
            weight = max(w for w, _ in entry.pairs)
            reps = [r for w, r in entry.pairs if w == weight]
            if len(reps) >= 2 and min(reps) >= a.hi:
                weight += a.inc
            elif max(reps) < a.lo:
                weight = max(0, weight - a.inc)
        return weight


def _round(x, step=5):
    return step * round(x / step)


def label_of(ex):
    return MAIN[ex] if ex in MAIN else ACC[ex].label


def did(ex, pairs):
    unit = " s" if ex in ACC and ACC[ex].hold else ""
    return ", ".join(f"{'bodyweight' if w == 0 else f'{w:g} lb'} x {r}{unit}" for w, r in pairs)


def results(book, day):
    """What was actually lifted that day, for the calendar description."""
    return [f"{label_of(x.exercise)}: {did(x.exercise, x.pairs)}" + (f" (RPE {x.rpe:g})" if x.rpe else "") for x in book.log if x.date == day]


def change(ex, now, before):
    """How one set of results compares with an earlier one: the heaviest weight, and the repetitions done with everything."""
    lb = max(w for w, _ in now) - max(w for w, _ in before)
    reps = sum(r for _, r in now) - sum(r for _, r in before)
    unit = "s" if ex in ACC and ACC[ex].hold else "rep" if abs(reps) == 1 else "reps"
    return ", ".join([f"{lb:+g} lb"] * bool(lb) + [f"{reps:+d} {unit}"] * bool(reps)) or "same as last time"


def goal(ex, stage, book, day, light=False):
    """Sets, repetitions and weight for the day. The weight is None while it is not known."""
    plan = STAGES["recovery" if light else stage]
    if ex in MAIN:
        sets, reps, pct, top = plan.sets, plan.reps, plan.share, book.max(ex, day)
        if ex == "deadlift":
            sets, reps, pct = min(sets, 3), min(reps, 6), pct - 0.02
        return LiftGoal(sets=sets, lo=reps, hi=reps, weight=None if top is None else _round(top * pct), step=5)
    a = ACC[ex]
    return LiftGoal(sets=max(1, a.sets + plan.change), lo=a.lo, hi=a.hi, weight=book.accessory(ex, day), step=a.inc or 5, unit=a.unit, hold=a.hold)


def line(ex, stage, book, day, light=False):
    g = goal(ex, stage, book, day, light)
    w = g.weight
    if ex in MAIN:
        if w is None:
            return f"{MAIN[ex]}: {g.sets} sets x {g.hi} reps, choose a weight at RPE 7, rest 2 min"
        side = f" ({(w - 45) / 2:g} lb per side + 45 lb bar)" if ex != "squat" and w >= 45 else ""
        return f"{MAIN[ex]}: {g.sets} sets x {g.hi} reps at {w} lb{side}, rest 2-3 min"
    if w is None:
        load = "choose a weight at RPE 7-8" + (f" ({g.unit})" if g.unit else "")
    elif w == 0:
        load = "bodyweight"
    else:
        load = f"{w:g} lb"
    unit = f" {g.unit}" if g.unit and w else ""
    return f"{ACC[ex].label}: {g.sets} sets x {g.lo}-{g.hi} {'s' if g.hold else 'reps'}, {load}{unit}, rest 60-90 s"


def text(which, stage, book, day, light_legs=False):
    name, minutes = SESSIONS[which].name, SESSIONS[which].minutes
    if stage in ("recovery", "taper", "maintain"):
        minutes = round(minutes * 0.7 / 5) * 5
    lines = [line(x, stage, book, day, light_legs and x == "deadlift") for x in exercises(which, day)]
    body = (f"Purpose: {STAGES[stage].purpose}\nAbout {minutes} min. Leave 2 reps in reserve on every set unless told otherwise.\n"
            "Warm up: 5 min easy cardio, then 2-3 lighter sets of the first lift.\n\n" + "\n".join(lines)
            + f"\n\n{NOTES[which]}\n{book.how}")
    return name, minutes, body
