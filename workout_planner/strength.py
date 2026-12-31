"""Push / pull / legs sessions whose weights follow the athlete's own log.

Main lifts use a percentage of estimated 1-rep max. Everything else uses double progression:
add reps until every set reaches the top of the range, then add weight.
"""
from .models import Accessory, GymSession, GymStage

MAIN = {"bench": "Barbell bench press", "deadlift": "Deadlift", "squat": "Back or goblet squat"}


def _acc(label, sets, lo, hi, start, inc, unit=""):
    return Accessory(label=label, sets=sets, lo=lo, hi=hi, start=start, inc=inc, unit=unit)


ACC = {
    "ohp": _acc("Standing overhead press", 3, 6, 10, None, 5),
    "incline_press": _acc("Incline dumbbell press", 2, 8, 12, None, 5, "each hand"),
    "pec_fly": _acc("Pec fly machine", 2, 10, 15, None, 10),
    "pushdown": _acc("Triceps push-down", 2, 10, 15, None, 5),
    "skullcrusher": _acc("Skull crusher", 2, 10, 12, None, 5),
    "lateral_raise": _acc("Side deltoid raise", 3, 10, 15, None, 2.5, "each hand"),
    "plate_rotation": _acc("Half-kneeling plate rotation", 2, 8, 12, None, 10, "per side"),
    "pullup": _acc("Wide pull-up", 3, 5, 8, 0, 5),
    "row": _acc("Row", 3, 8, 12, None, 5, "each side"),
    "pulldown": _acc("Lat pull-down", 2, 8, 12, None, 10),
    "face_pull": _acc("Face pull", 2, 12, 20, None, 5),
    "curl": _acc("Biceps curl", 2, 8, 12, None, 2.5, "each hand"),
    "hammer_curl": _acc("Hammer curl", 2, 8, 12, None, 2.5, "each hand"),
    "leg_raise": _acc("Hanging leg raise", 3, 8, 15, 0, 5),
    "split_squat": _acc("Rear-foot-elevated split squat", 2, 8, 12, None, 5, "each hand, per leg"),
    "ham_curl": _acc("Hamstring curl", 2, 8, 12, None, 10),
    "calf_raise": _acc("Standing calf raise", 3, 10, 15, None, 10),
    "soleus_raise": _acc("Seated (bent-knee) calf raise", 3, 12, 20, None, 10),
}

STAGES = {name: GymStage(sets=sets, reps=reps, share=share, change=change, purpose=purpose) for name, sets, reps, share, change, purpose in (
    ("volume", 3, 8, 0.72, 0, "Build muscle and technique: moderate weight, more reps."),
    ("strength", 4, 6, 0.77, 0, "Turn it into strength: heavier, fewer reps."),
    ("heavy", 4, 4, 0.83, 0, "Peak strength while running quality rises. Long rests, no grinding."),
    ("maintain", 2, 5, 0.80, -1, "Hold strength with little fatigue while long runs peak."),
    ("recovery", 2, 6, 0.65, -1, "Easy week: same movements, clearly lighter."),
    ("taper", 2, 5, 0.65, -1, "Keep the movement, arrive fresh."))}

# reps completed on every set -> share of max that the blocks above prescribe for it
REP_SHARE = [(8, 0.72), (6, 0.77), (5, 0.80), (4, 0.83)]

SESSIONS = {
    "push": GymSession(name="Gym: push + core", minutes=55, exercises=(
        "bench", "ohp", "incline_press", "pec_fly", "pushdown", "skullcrusher", "lateral_raise", "plate_rotation")),
    "pull": GymSession(name="Gym: pull + deadlift", minutes=55, exercises=(
        "pullup", "deadlift", "row", "pulldown", "face_pull", "curl", "hammer_curl", "leg_raise")),
    "legs": GymSession(name="Gym: runner's legs", minutes=35, exercises=("squat", "split_squat", "ham_curl", "calf_raise", "soleus_raise")),
}
NOTES = {
    "push": "Pair push-downs with skull crushers, and side raises with rotations, to save time.",
    "pull": "Deadlift second, while fresh. Stop every set with clean form left.",
    "legs": "Calf and soleus work protects you as mileage rises: slow lowering, full range. Finish with side plank 2 x 40 s per side.",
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


def results(book, day):
    """What was actually lifted that day, for the calendar description."""
    out = []
    for x in book.log:
        if x.date == day:
            sets = ", ".join(f"{'bodyweight' if w == 0 else f'{w:g} lb'} x {r}" for w, r in x.pairs)
            label = label_of(x.exercise)
            out.append(f"{label}: {sets}" + (f" (RPE {x.rpe:g})" if x.rpe else ""))
    return out


def line(ex, stage, book, day, light=False):
    plan = STAGES["recovery" if light else stage]
    sets, reps, pct = plan.sets, plan.reps, plan.share
    if ex in MAIN:
        label, top = MAIN[ex], book.max(ex, day)
        if ex == "deadlift":
            sets, reps, pct = min(sets, 3), min(reps, 6), pct - 0.02
        if top is None:
            return f"{label}: {sets} sets x {reps} reps, choose a weight at RPE 7, rest 2 min"
        w = _round(top * pct)
        side = f" ({(w - 45) / 2:g} lb per side + 45 lb bar)" if ex != "squat" and w >= 45 else ""
        return f"{label}: {sets} sets x {reps} reps at {w} lb{side}, rest 2-3 min"
    a, w = ACC[ex], book.accessory(ex, day)
    n = max(1, a.sets + plan.change)
    if w is None:
        load = "choose a weight at RPE 7-8" + (f" ({a.unit})" if a.unit else "")
    elif w == 0:
        load = "bodyweight"
    else:
        load = f"{w:g} lb"
    unit = f" {a.unit}" if a.unit and w else ""
    return f"{a.label}: {n} sets x {a.lo}-{a.hi} reps, {load}{unit}, rest 60-90 s"


def text(which, stage, book, day, light_legs=False):
    name, exercises, minutes = (s := SESSIONS[which]).name, s.exercises, s.minutes
    if stage in ("recovery", "taper", "maintain"):
        minutes = round(minutes * 0.7 / 5) * 5
    lines = [line(x, stage, book, day, light_legs and x == "deadlift") for x in exercises]
    body = (f"Purpose: {STAGES[stage].purpose}\nAbout {minutes} min. Leave 2 reps in reserve on every set unless told otherwise.\n"
            "Warm up: 5 min easy cardio, then 2-3 lighter sets of the first lift.\n\n" + "\n".join(lines)
            + f"\n\n{NOTES[which]}\n{book.how}")
    return name, minutes, body
