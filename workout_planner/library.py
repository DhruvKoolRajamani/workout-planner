"""Workout templates.

Each builder returns a Workout whose steps are the single source for duration, distance,
load and the Intervals.icu text, so those can never disagree with each other.
Load = hours x intensity^2 x 100, intensity being the fraction of threshold pace or FTP.
"""
import re
from . import strength as gym
from .models import FatigueTest, Step, Workout

MILE = 1609.344
EASY, STEADY, MP, TEMPO, THRESH, VO2 = (76, 83), (80, 86), (84, 88), (89, 93), (96, 100), (103, 106)
JOG, STRIDE = (68, 76), (105, 112)
HALF, VO2_LONG, VO2_SHORT, SPRINT = (97, 100), (101, 105), (106, 112), (112, 125)


class Speed(float):
    """Threshold speed in m/s, with what the workout texts say about this athlete."""
    easy_hr = hard_hr = None
    tests = {}                  # sport -> FatigueTest
    goals = {}                  # "half" or "marathon" -> m/s of the target time

    def pace(self, kind):
        """Race pace as a range in % of threshold: from the target time, but never faster than anyone can hold for that distance."""
        usual, least, most = {"half": (HALF, 88, 101), "marathon": (MP, 76, 93)}[kind]
        if kind not in self.goals:
            return usual
        middle = min(most, max(least, round(self.goals[kind] / self * 100)))
        return middle - 2, middle + 1

    def named(self, kind):
        s = round(MILE / (self.goals.get(kind) or self * sum(self.pace(kind)) / 200))
        return f"your goal pace ({s // 60}:{s % 60:02} per mile)" if kind in self.goals else f"{kind}-marathon pace ({s // 60}:{s % 60:02} per mile)"


def _fmt(step, sport):
    if step.miles:
        amount = f"{step.miles:g}mi"
    else:
        m, s = divmod(int(step.seconds), 60)
        amount = (f"{m}m" if m else "") + (f"{s}s" if s else "")
    unit = "% Pace" if sport == "Run" else "%"
    cue = f"{step.cue} " if step.cue else ""
    if step.free:
        return f"- {cue}{amount} freeride"
    return f"- {cue}{amount} {step.pct[0]}-{step.pct[1]}{unit}"


def _build(kind, name, sport, purpose, coaching, blocks, speed=0.0, hard=False):
    """blocks: list of (repeat, [Step])."""
    text, secs, metres, load = [], 0.0, 0.0, 0.0
    for reps, steps in blocks:
        lines = ([f"{reps}x"] if reps > 1 else []) + [_fmt(s, sport) for s in steps]
        text.append("\n".join(lines))
        for s in steps:
            t = (s.seconds or s.miles * MILE / (speed * s.mid)) * reps
            secs += t
            load += t / 3600 * s.mid**2 * 100
            if sport == "Run":
                metres += t * speed * s.mid
    description = f"Purpose: {purpose}\n{coaching}\n\n" + "\n\n".join(text)
    return Workout(kind=kind, name=name, sport=sport, purpose=purpose, minutes=round(secs / 60), load=round(load), km=round(metres / 1000, 1),
                   hard=hard, leg_stress=hard and sport == "Run", description=description, coaching=coaching, blocks=blocks)


def easy_note(speed):
    hr = getattr(speed, "easy_hr", None)
    return ("Conversational. " + (f"If heart rate goes above {hr} bpm (top of Zone 2), slow down or walk." if hr else
                                  "If you cannot talk in full sentences, slow down or walk.") + " RPE 3-4.")


def easy_run(speed, minutes=40, strides=0, miles=None, hills=0):
    if miles:
        return _build("easy_run", f"Easy run {miles:g} mi", "Run", "Aerobic volume at low cost.", easy_note(speed),
                      [(1, [Step(EASY, miles=miles, cue="Easy")])], speed)
    minutes = max(20, 5 * round(minutes / 5))
    if hills:
        return _build("easy_run", f"Easy run {minutes} min + {hills} hill sprints", "Run", "Power and stiffness for a cheaper stride, with little fatigue.",
                      easy_note(speed) + " Sprint 10 s up a steep hill (6-8%), nearly all out, then walk down until fully rested. Ignore the pace on the hill. "
                      "On a treadmill, do relaxed 20 s strides on the flat instead.",
                      [(1, [Step(EASY, (minutes - 2 * hills) * 60, cue="Easy")]),
                       (hills, [Step(SPRINT, 10, cue="Hill sprint"), Step((50, 65), 110, cue="Walk back")])], speed)
    if strides:
        blocks = [(1, [Step(EASY, (minutes - 2 * strides) * 60, cue="Easy")]),
                  (strides, [Step(STRIDE, 20, cue="Stride, fast and relaxed"), Step(JOG, 100, cue="Jog")])]
    else:
        blocks = [(1, [Step(EASY, minutes * 60, cue="Easy")])]
    return _build("easy_run", f"Easy run {minutes} min" + (f" + {strides} strides" if strides else ""), "Run",
                  "Aerobic base and tissue adaptation at low cost.", easy_note(speed), blocks, speed)


def recovery_run(speed, minutes=25):
    return _build("recovery_run", f"Recovery run {minutes} min", "Run", "Blood flow without new fatigue.",
                  "Slower than feels necessary. RPE 2-3.", [(1, [Step(JOG, minutes * 60, cue="Very easy")])], speed)


def long_run(speed, miles, mp_miles=0):
    fuel = " Practise race fuelling: 40-60 g carbohydrate per hour plus fluids." if miles >= 11 else ""
    if mp_miles:
        end = 1
        blocks = [(1, [Step(EASY, miles=miles - mp_miles - end, cue="Easy"),
                       Step(paced(speed).pace("marathon"), miles=mp_miles, cue="Marathon pace"), Step(EASY, miles=end, cue="Easy")])]
        name, purpose = f"Long run {miles:g} mi with {mp_miles:g} mi at MP", "Hold marathon effort on tired legs."
    else:
        blocks = [(1, [Step(EASY, miles=miles, cue="Easy")])]
        name, purpose = f"Long run {miles:g} mi", "Endurance, durability and fuel use."
    w = _build("long_run", name, "Run", purpose, easy_note(speed) + fuel, blocks, speed, hard=True)
    return w


QUALITY = {
    "vo2_1min": ("VO2 max 8 x 1 min", "Raise VO2 max: many short, fast repeats.", "RPE 8-9 on, truly easy off.",
                 [(8, [Step(VO2_SHORT, 60, cue="Fast"), Step(JOG, 60, cue="Jog")])]),
    "vo2_4x4": ("VO2 max 4 x 4 min", "Raise VO2 max: long repeats that hold heart rate near 90% of max.",
                "RPE 8-9.{hr}",
                [(4, [Step(VO2_LONG, 240, cue="Hard"), Step(JOG, 180, cue="Jog")])]),
    "half_10": ("Half-marathon pace 3 x 10 min", "Make {half} feel normal.", "RPE 7, even splits.",
                [(3, [Step(HALF, 600, cue="Half pace"), Step(JOG, 120, cue="Jog")])]),
    "half_20": ("Half-marathon pace 2 x 18 min", "Longest goal-pace work before the half.", "RPE 7-8, even splits.",
                [(2, [Step(HALF, 1080, cue="Half pace"), Step(JOG, 180, cue="Jog")])]),
    "hills": ("Hill repeats 8 x 45 s", "Running strength with little joint-speed stress.", "Hard uphill effort, RPE 8, on a 5-8% slope. Go by effort: the pace will be slower than on the flat. Jog back down.",
              [(8, [Step(THRESH, 45, cue="Uphill"), Step(JOG, 90, cue="Jog down")])]),
    "steady": ("Steady run 2 x 10 min", "Bridge from easy running to tempo.", "Comfortably hard at most, RPE 5.",
               [(2, [Step(MP, 600, cue="Steady"), Step(JOG, 120, cue="Jog")])]),
    "tempo_short": ("Tempo 3 x 7 min", "Raise the pace you can sustain aerobically.", "RPE 6-7, short phrases only.",
                    [(3, [Step(TEMPO, 420, cue="Tempo"), Step(JOG, 120, cue="Jog")])]),
    "tempo_long": ("Tempo 2 x 13 min", "Extend time at tempo.", "RPE 6-7, even pacing.",
                   [(2, [Step(TEMPO, 780, cue="Tempo"), Step(JOG, 180, cue="Jog")])]),
    "threshold": ("Threshold 4 x 6 min", "Lift lactate threshold.", "RPE 7-8. Stop a rep early if form breaks down.",
                  [(4, [Step(THRESH, 360, cue="Threshold"), Step(JOG, 90, cue="Jog")])]),
    "threshold_long": ("Threshold 5 x 6 min", "Lift lactate threshold, which sets how fast a half marathon can be.", "RPE 7-8. Stop a rep early if form breaks down.",
                       [(5, [Step(THRESH, 360, cue="Threshold"), Step(JOG, 90, cue="Jog")])]),
    "speed_30s": ("Speed 10 x 30 s", "Leg speed, so goal pace feels slow.", "Fast but relaxed, RPE 8-9. Jog until you can repeat it cleanly.",
                  [(10, [Step(SPRINT, 30, cue="Fast"), Step(JOG, 90, cue="Jog")])]),
    "vo2": ("VO2 max 5 x 3 min", "Raise VO2 max: 15 minutes of hard work.", "RPE 8, last rep as fast as the first.",
            [(5, [Step(VO2, 180, cue="Hard"), Step(JOG, 150, cue="Jog")])]),
    "mp": ("Marathon pace 2 x 20 min", "Rehearse race rhythm.", "Controlled, RPE 5-6.",
           [(2, [Step(MP, 1200, cue="Marathon pace"), Step(JOG, 180, cue="Jog")])]),
    "sharpen": ("Sharpener 3 x 5 min at MP", "Stay sharp during the taper.", "Finish feeling you could do more.",
                [(3, [Step(MP, 300, cue="Marathon pace"), Step(JOG, 120, cue="Jog")])]),
}


def paced(speed):
    return speed if isinstance(speed, Speed) else Speed(speed)


RACE_PACE = {"Half pace": "half", "Marathon pace": "marathon"}


def quality_run(speed, which):
    name, purpose, note, main = QUALITY[which]
    speed = paced(speed)
    main = [(n, [s.model_copy(update={"pct": speed.pace(RACE_PACE[s.cue])}) if s.cue in RACE_PACE else s for s in steps]) for n, steps in main]
    hr = f" Heart rate should reach about {speed.hard_hr} bpm late in each repeat." if speed.hard_hr else ""
    purpose, note = purpose.format(half=speed.named("half")), note.format(hr=hr)
    blocks = [(1, [Step(JOG, 720, cue="Warm up")]), *main, (1, [Step(JOG, 480, cue="Cool down")])]
    return _build("quality_run", name, "Run", purpose,
                  "Warm up with leg swings, ankle rocks and skips. " + note, blocks, speed, hard=True)


def ride(minutes, tempo=False):
    minutes = max(25, 5 * round(minutes / 5))
    if tempo and minutes >= 50:
        blocks = [(1, [Step((50, 60), 600, cue="Warm up")]),
                  (2, [Step((80, 87), 600, cue="Tempo"), Step((55, 60), 300, cue="Easy spin")]),
                  *([(1, [Step((62, 70), (minutes - 50) * 60, cue="Endurance")])] if minutes > 50 else []),
                  (1, [Step((45, 55), 600, cue="Cool down")])]
        return _build("tempo_ride", f"Tempo ride {minutes} min", "Ride", "Aerobic stimulus without impact.",
                      "Seated, 85-95 rpm.", blocks)
    blocks = [(1, [Step((50, 60), 300, cue="Warm up"), Step((64, 72), (minutes - 10) * 60, cue="Endurance"),
                   Step((45, 55), 300, cue="Cool down")])]
    return _build("endurance_ride", f"Endurance ride {minutes} min", "Ride", "Aerobic volume without impact.",
                  "Zone 2 throughout, 85-95 rpm. Keep it easy enough to talk.", blocks)


def vo2_ride():
    return _build("vo2_ride", "VO2 max ride 6 x 3 min", "Ride", "Raise VO2 max without running impact.",
                  "RPE 8-9, 90-100 rpm. Not a ride for meetings.",
                  [(1, [Step((50, 65), 600, cue="Warm up")]),
                   (6, [Step((106, 114), 180, cue="Hard"), Step((45, 55), 180, cue="Easy spin")]),
                   (1, [Step((45, 55), 480, cue="Cool down")])], hard=True)


def threshold_ride():
    return _build("threshold_ride", "Bike threshold 3 x 8 min", "Ride", "Replace a hard run without the impact.",
                  "RPE 7.", [(1, [Step((50, 65), 600, cue="Warm up")]),
                             (3, [Step((92, 98), 480, cue="Threshold"), Step((50, 55), 180, cue="Easy spin")]),
                             (1, [Step((45, 55), 480, cue="Cool down")])], hard=True)


# ---------- tests ----------

STRAP = "WEAR YOUR HEART-RATE STRAP, and check that it is the heart-rate source before you start."


def can_test(w):
    """A fatigue test fits runs and rides that begin easily, once."""
    return w.sport in ("Run", "Ride") and not w.tested and bool(w.blocks) and w.blocks[0][1][0].cue in ("Warm up", "Easy", "Very easy")


def with_fatigue_test(w, speed):
    """The same session opening with the submaximal fatigue test: always the same warm-up, then the test, then a minute of standing still.

    Intervals.icu finds the test by itself. It takes the place of easy time, so the session stays about as long.
    """
    run = w.sport == "Run"
    t = getattr(speed, "tests", {}).get(w.sport) or FatigueTest()
    opening = [Step(JOG if run else (50, 65), 720 if run else 600, cue="Warm up"),
               Step((t.percent - 1, t.percent + 1), t.seconds, cue="Fatigue test, steady"),
               Step((20, 40) if run else (30, 40), 60, cue="Stand still or walk" if run else "Spin very easily, sit still")]
    (_, (first, *rest)), *more = w.blocks
    spent = sum(s.seconds for s in opening)
    if first.cue == "Warm up":
        spent -= first.seconds
        easy, rest = (rest[0], rest[1:]) if rest else (None, [])
    else:
        easy = first
    if easy is None:
        opening.append(Step(JOG if run else (50, 60), 120, cue="Easy"))      # let the heart rate settle before the hard part
    elif easy.miles:
        gone = sum(s.seconds * speed * s.mid for s in opening) / MILE
        opening.append(easy.model_copy(update={"miles": max(0.5, round(easy.miles - gone, 1))}))
    else:
        opening.append(easy.model_copy(update={"seconds": max(180, easy.seconds - spent)}))
    how = f"{t.seconds // 60} min" + (f" at {t.label}" if t.label else "")
    after = "stop or walk" if run else "spin very easily and sit still"
    note = (f"Fatigue test: {how}, held steady and never faster. Then {after} for a minute with the recording still running (auto-pause off). "
            "Afterwards enter how hard the test felt (RPE 1-10) on the activity in Intervals.icu; without it there is no result.")
    new = _build(w.kind, w.name + " + fatigue test", w.sport, w.purpose, f"{STRAP}\n{note}\n{w.coaching}",
                 [(1, opening + rest), *more], speed, hard=w.hard)
    new.indoor, new.tested = w.indoor, True
    return new


def threshold_test_run(speed):
    w = _build("quality_run", "Threshold test 30 min", "Run", "Find your current threshold pace and threshold heart rate.",
               f"{STRAP}\nOnly when rested, on a flat route or a track. Run the 30 min alone as hard as you can hold evenly; ignore the target pace. "
               "Your average pace over the 30 min is your threshold pace, and your average heart rate over its last 20 min is your threshold heart rate. "
               "Enter both in Intervals.icu under Settings, Run.",
               [(1, [Step(JOG, 900, cue="Warm up"), Step((97, 106), 1800, cue="All out, even"), Step(JOG, 600, cue="Cool down")])], speed, hard=True)
    w.tested = True
    return w


def ftp_test():
    w = _build("ftp_test", "FTP test 20 min", "Ride", "Find your current FTP.",
               f"{STRAP}\nOnly when rested. Switch the trainer from ERG to Level or Slope mode for the two all-out efforts, or it holds you at a fixed power. "
               "FTP is about 95% of your average power over the 20 min; Intervals.icu estimates it by itself (eFTP). "
               "The Wahoo ELEMNT's own workout '20 Minute FTP Test' does the same job: ride that instead if you like, and this one only keeps the day free.",
               [(1, [Step((50, 65), 1200, cue="Warm up"), Step((105, 115), 300, cue="All out, ERG off", free=True), Step((45, 55), 600, cue="Easy spin"),
                     Step((98, 108), 1200, cue="All out and even, ERG off", free=True), Step((45, 55), 600, cue="Cool down")])], hard=True)
    w.tested = True
    return w


def ramp_test():
    w = _build("ftp_test", "FTP ramp test", "Ride", "Find your current FTP without pacing.",
               f"{STRAP}\nOnly when rested. ERG mode on: the power rises every minute. Stay seated and stop when you cannot turn the pedals any more, then skip to the cool-down. "
               "FTP is about 75% of your best minute. Intervals.icu does not read ramp tests, so enter it yourself under Settings, Ride.",
               [(1, [Step((50, 55), 300, cue="Warm up"), *(Step((p, p), 60, cue="Ramp") for p in range(55, 156, 5)), Step((40, 50), 600, cue="Cool down")])], hard=True)
    w.tested = True
    return w


MOBILITY = {
    "lower": """Ankle: knee-to-wall rocks 2 sets x 12 per side
Calf: straight-knee stretch 2 x 40 s per side, bent-knee 2 x 40 s per side
Hip: half-kneeling hip flexor 2 x 45 s per side, 90/90 switches 2 sets x 8 per side
Glute: figure-four stretch 2 x 40 s per side
Hamstring: active straight-leg raises 2 sets x 10 per side
Finish: 2 min slow nasal breathing, legs up""",
    "upper": """Thoracic: open books 2 sets x 8 per side, foam-roller extensions 2 sets x 8
Shoulder: wall slides 2 sets x 10, band pull-aparts 2 sets x 15
Chest and lats: doorway stretch 2 x 40 s, bench lat stretch 2 x 40 s
Hip: couch stretch 2 x 45 s per side
Ankle: knee-to-wall rocks 2 sets x 10 per side
Finish: 2 min slow nasal breathing""",
}


def mobility(minutes=20, focus="lower"):
    return Workout(kind="mobility", name=f"Mobility: {focus} body", sport="Workout", purpose="Restore range of motion.", minutes=minutes,
                   description=f"Purpose: Restore range of motion.\nAbout {minutes} min, never into pain.\n\n{MOBILITY[focus]}")


def strength(which, stage, book, day, light_legs=False):
    name, minutes, text = gym.text(which, stage, book, day, light_legs)
    heavy = which in ("pull", "legs") and stage not in ("recovery", "taper") and not light_legs
    return Workout(kind=f"gym_{which}", name=name, sport="WeightTraining", purpose=gym.STAGES[stage].purpose, minutes=minutes, leg_stress=heavy, description=text)


def _more(blocks):
    """One more repeat, or with three or fewer, repeats about a tenth longer."""
    at = max(range(len(blocks)), key=lambda i: blocks[i][0])
    reps, (work, *rest) = blocks[at]
    longer = work.seconds if reps > 3 else 60 * max(round(work.seconds / 60) + 1, round(work.seconds * 1.1 / 60))
    new = (reps + (reps > 3), [work.model_copy(update={"seconds": longer}), *rest])
    return [*blocks[:at], new, *blocks[at + 1:]], new[0], longer


def bare(name):
    return name.removesuffix(" (indoor)").removesuffix(" (outdoor)")


def harder(w, speed):
    """The same session one notch up, or None if it has no such version."""
    if w.tested:
        return None
    if w.kind == "long_run":
        miles = sum(s.miles or 0 for _, steps in w.blocks for s in steps)
        fast = sum(s.miles or 0 for _, steps in w.blocks for s in steps if s.cue == "Marathon pace")
        return long_run(speed, miles + min(1, max(0.5, round(miles * 0.1 * 2) / 2)), fast)
    if w.kind == "easy_run":
        fast = next(((n, steps[0].cue) for n, steps in w.blocks if n > 1), None)
        if not fast:
            return easy_run(speed, w.minutes, strides=6) if w.minutes >= 30 else None
        return easy_run(speed, w.minutes + 5, **{"hills" if fast[1] == "Hill sprint" else "strides": fast[0] + 2})
    if w.kind == "endurance_ride":
        return ride(max(50, w.minutes), tempo=True) if w.minutes >= 40 else None
    if w.kind == "tempo_ride":
        return ride(w.minutes + 10, tempo=True)
    if w.kind in ("quality_run", "vo2_ride", "threshold_ride"):
        blocks, reps, seconds = _more(w.blocks)
        size = f"{reps} x {seconds // 60:.0f} min" if seconds >= 60 else f"{reps} x {seconds:.0f} s"
        return _build(w.kind, re.sub(r"\d+ x \d+ (min|s)\b", size, w.name), w.sport, w.purpose, w.coaching, blocks, speed, hard=w.hard)
    return None


def rest_day():
    return Workout(kind="rest", name="Rest day", sport="Rest", purpose="Absorb the training.", minutes=0)


# Everything the athlete can pick for any day: id -> (description, builder(speed, minutes, miles))
POOL = {
    "easy-run": ("conversational; --minutes or --miles", lambda s, m, d: easy_run(s, m or 40, miles=d)),
    "long-run": ("--miles, default 8", lambda s, m, d: long_run(s, d or 8)),
    "strides": ("easy run with 6 fast 20 s strides", lambda s, m, d: easy_run(s, m or 40, strides=6)),
    "vo2-run": ("8 x 1 min fast", lambda s, m, d: quality_run(s, "vo2_1min")),
    "vo2-4x4": ("4 x 4 min hard", lambda s, m, d: quality_run(s, "vo2_4x4")),
    "tempo-run": ("3 x 7 min", lambda s, m, d: quality_run(s, "tempo_short")),
    "vo2-5x3": ("5 x 3 min hard", lambda s, m, d: quality_run(s, "vo2")),
    "speed-30s": ("10 x 30 s fast", lambda s, m, d: quality_run(s, "speed_30s")),
    "hill-sprints": ("easy run with 6 all-out 10 s hill sprints", lambda s, m, d: easy_run(s, m or 40, hills=6)),
    "threshold-long": ("5 x 6 min", lambda s, m, d: quality_run(s, "threshold_long")),
    "threshold-run": ("4 x 6 min", lambda s, m, d: quality_run(s, "threshold")),
    "half-pace": ("3 x 10 min at half-marathon pace", lambda s, m, d: quality_run(s, "half_10")),
    "hills": ("8 x 45 s uphill", lambda s, m, d: quality_run(s, "hills")),
    "easy-ride": ("steady Zone 2, fine during meetings; --minutes", lambda s, m, d: ride(m or 60)),
    "tempo-ride": ("2 x 10 min tempo; --minutes", lambda s, m, d: ride(m or 60, tempo=True)),
    "vo2-ride": ("6 x 3 min hard", lambda s, m, d: vo2_ride()),
    "threshold-ride": ("3 x 8 min", lambda s, m, d: threshold_ride()),
    "fatigue-test-run": ("easy run with a 3 min test of how fresh you are; --minutes or --miles",
                         lambda s, m, d: with_fatigue_test(easy_run(s, m or 40, miles=d), s)),
    "fatigue-test-ride": ("easy ride with a 3 min test of how fresh you are; --minutes", lambda s, m, d: with_fatigue_test(ride(m or 60), s)),
    "threshold-test-run": ("30 min all out, to reset your pace and heart-rate zones", lambda s, m, d: threshold_test_run(s)),
    "ftp-test-20": ("20 min all out, to reset your power zones", lambda s, m, d: ftp_test()),
    "ftp-test-ramp": ("power rises each minute until you stop", lambda s, m, d: ramp_test()),
    "push": ("chest, shoulders, triceps, core", None),
    "pull": ("back, biceps, deadlift, core", None),
    "legs": ("squat, single-leg, calves", None),
    "mobility": ("20 min", lambda s, m, d: mobility(m or 20)),
    "rest": ("nothing", lambda s, m, d: rest_day()),
}


def scaled(w, speed, f):
    """The same session at a fraction of its size; hard sessions become easy below 75%."""
    if w.kind == "long_run":
        return long_run(speed, min(round(w.km / 1.609 * 2) / 2, max(4, round(w.km / 1.609 * f * 2) / 2)))
    if w.kind == "quality_run":
        return w if f >= 0.75 else easy_run(speed, 40)
    if w.kind in ("easy_run", "recovery_run"):
        return easy_run(speed, w.minutes * f)
    if w.sport == "Ride":
        return w if w.hard and f >= 0.75 else ride(w.minutes * f)
    return w
