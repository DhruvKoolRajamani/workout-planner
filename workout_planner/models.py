"""Every record the planner passes around, as Pydantic models.

Base classes: Record can be edited in place and checks each change; Frozen cannot be changed; Remote is what Intervals.icu
sends, of which only the fields named here are kept.
"""
from datetime import date as Date
from datetime import timedelta
from typing import Annotated, Literal, TypeVar

from pydantic import BaseModel, BeforeValidator, Field, WrapSerializer, model_validator

GymDay = Literal["push", "pull", "legs"]
Feel = Literal["fresh", "normal", "tired", "exhausted"]
Stage = Literal["volume", "strength", "heavy", "maintain", "recovery", "taper"]
Avoid = Literal["runs", "fast-runs", "heavy-legs"]
Goal = Literal["fitness", "5k", "10k", "half", "marathon", "ride"]
Weekday = Annotated[int, Field(ge=0, le=6)]          # 0 = Monday
Hours = Annotated[float, Field(ge=0, le=25)]
Num = int | float                                    # stays what it was, so 5 is never shown as 5.0
T = TypeVar("T")
# A dictionary that Parquet keeps as a map: read and written there as (key, value) pairs.
Keyed = Annotated[dict[str, T], BeforeValidator(dict), WrapSerializer(lambda d, dump: list(dump(d).items()))]


class Record(BaseModel, extra="forbid", validate_assignment=True):
    pass


class Frozen(BaseModel, extra="forbid", frozen=True):
    pass


class Remote(BaseModel, extra="ignore", frozen=True):
    pass


# ---------- config.toml and .env ----------

class Place(Frozen):
    name: str
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    tz: str | None = None


class AthleteConfig(Frozen):
    timezone: str


class PlanConfig(Frozen):
    profile: Literal["marathon", "as_written"]
    start_weekly_hours: Num
    max_weekly_hours: Num
    max_ride_minutes: int
    swap_window_days: int
    publish_from: Date | None = None


class Days(Frozen):
    """The weekday of each kind of session."""
    quality: Weekday
    easy: Weekday
    extra_easy: Weekday
    long: Weekday
    ride: Weekday
    ride_long: Weekday
    push: Weekday
    pull: Weekday
    legs: Weekday
    rest: Weekday


class Guardrails(Frozen):
    max_total_step: Num
    max_run_step: Num
    form_tired: Num
    form_rest: Num
    load_tolerance: Num
    hrv_drop: Num
    rhr_rise: Num
    max_step_ups: int = 2                       # harder sessions in 7 days because of good recovery


class SportWeather(Frozen):
    min_c: Num
    max_c: Num
    sunny_only: bool
    max_rain_chance: Num
    winter_window: tuple[int, int]
    summer_window: tuple[int, int]


class WeatherConfig(Frozen):
    winter_months: tuple[int, ...]
    run: SportWeather
    ride: SportWeather


class WebConfig(Frozen):
    host: str
    port: int
    https_port: int
    domain: str
    public: str = ""                             # the name it has on the internet, if any


class Config(Frozen):
    athlete: AthleteConfig
    plan: PlanConfig
    days: Days
    guardrails: Guardrails
    location: Place
    weather: WeatherConfig
    web: WebConfig
    gym: tuple[GymDay, ...] = ("push", "pull", "legs")
    avoid: tuple[Avoid, ...] = ()


class Env(BaseModel, extra="ignore", frozen=True):
    """.env; names there are in capitals."""
    intervals_athlete_id: str = ""
    intervals_api_key: str = Field("", repr=False)
    intervals_client_id: str = ""
    intervals_client_secret: str = Field("", repr=False)
    wp_session_secret: str = Field("", repr=False)
    duckdns_token: str = Field("", repr=False)
    wp_athletes: str = ""                         # who may sign in, separated by commas; empty: anyone with an Intervals.icu account

    def welcomes(self, athlete):
        allowed = {x.strip().lower() for x in self.wp_athletes.split(",") if x.strip()}
        return not allowed or athlete in allowed


class Login(Frozen):
    """What a sign-in on the web page left behind."""
    api_key: str | None = Field(None, repr=False)
    access_token: str | None = Field(None, repr=False)

    @property
    def secret(self):
        return self.access_token or self.api_key


class SignInAttempt(Frozen):
    """Remembered in the cookie while the browser is at Intervals.icu."""
    state: str
    verifier: str
    redirect: str


# ---------- what is stored for each athlete ----------

class Settings(Frozen):
    """The sign-up answers, and what was set at the first sign-in. None: not answered, so config.toml applies."""
    _old = model_validator(mode="before")(lambda x: {k: v for k, v in x.items() if k != "program"} if isinstance(x, dict) else x)     # no longer used
    timezone: str | None = None
    publish_from: Date | None = None
    signed_up: bool = False
    start_weekly_hours: Hours | None = None
    max_weekly_hours: Hours | None = None
    gym: list[GymDay] | None = None
    days: Days | None = None
    goal: Goal | None = None
    race_day: Date | None = None
    run_hours: Hours | None = None
    ride_hours: Hours | None = None
    avoid: list[Avoid] = []
    injuries: str = Field("", max_length=500)
    lifts: Keyed[float] = {}                    # starting points, lb: estimated 1-rep max of main lifts, last weight of the others


class Pick(Frozen):
    """A workout from the pool, chosen by the athlete."""
    pick: str
    minutes: int | None = None
    miles: float | None = None
    indoor: bool | None = None


class Added(Pick):
    date: Date
    slot: str
    auto: bool = False                          # made to hold gym results, not asked for


class ExtraSport(Frozen):
    date: Date
    sport: str
    minutes: int
    rpe: int
    load: float
    tracked: bool = False                       # Intervals.icu already shows a load for it


def _pair(x):
    return {"weight": x[0], "reps": x[1]} if isinstance(x, (list, tuple)) and len(x) == 2 else x


class LiftSet(Frozen):
    """Also accepted as a [weight, reps] pair."""
    _pairs = model_validator(mode="before")(_pair)
    weight: float = Field(ge=0, le=1000)        # lb; 0 is bodyweight
    reps: int = Field(ge=1, le=100)


class LiftLog(Frozen):
    date: Date
    exercise: str
    sets: list[LiftSet]
    rpe: float | None = None

    @property
    def pairs(self):
        return [(s.weight, s.reps) for s in self.sets]


class Illness(Frozen):
    start: Date
    end: Date | None = None
    fever: bool = False
    note: str = ""


class TripForm(Frozen):
    """Days away from home, without a bike."""
    start: Date
    end: Date
    run: bool = False                           # runs planned there stay
    gym: bool = False
    flight: Literal["short", "long"] | None = None                     # long: 3 hours or more
    zones: int = Field(0, ge=-12, le=12)        # hours the clock there is ahead of home; negative is behind


class Trip(TripForm):
    """A trip and what it did to the plan."""
    since: Date | None = None                   # entered late: what was before this day is left alone
    moved: Keyed[Date] = {}
    dropped: list[str] = []                     # sessions on other days that made room
    light: list[str] = []                       # gym sessions before a run that moved
    easy: list[str] = []
    solved: list[Date] = []                     # Mondays of the weeks that were rearranged


class Phone(Frozen):
    """Where the athlete's phone last was: its clock, and roughly (about 10 km) its position."""
    day: Date
    offset: int                                 # minutes ahead of UTC
    lat: float | None = None
    lon: float | None = None
    placed: Date | None = None                  # the day of the position


class Shift(Frozen):
    """Easy days after the phone turned up far away."""
    first: Date
    days: int
    zones: float                                # hours later than before; negative is west, 0 a long journey within the zone
    home: int                                   # the clock the body was used to, minutes ahead of UTC


class RestDay(Frozen):
    """A day cleared for recovery, and where its sessions went."""
    why: str
    moved: Keyed[Date] = {}
    dropped: list[str] = []
    about: str = ""
    off: bool = False                           # the athlete chose to train anyway


class Tuned(Frozen):
    """What a good recovery changed about a day: one session made harder, or a rest day that was no longer needed taken back."""
    key: str | None                             # the harder session
    why: str
    about: str
    off: bool = False                           # the athlete wants it as planned


class Checked(Frozen):
    """The last look at the plan after a sync."""
    at: str
    text: str


class Steady(Frozen):
    """The easy minutes of one activity, averaged. minutes 0: looked at, nothing usable."""
    day: Date
    sport: Literal["Run", "Ride"]
    minutes: int = 0
    hr: Num = 0
    work: Num = 0                               # m/s on the flat, or W
    rest: Num = 0                               # resting heart rate around that day
    drift: Num | None = None                    # % less effort per beat in the second half


class GymLoad(Frozen):
    """One finished gym session, by how hard it was instead of by heart rate alone."""
    day: Date
    id: str | None                              # the recording, if there is one
    kind: str | None                            # push, pull or legs
    recorded: Num                               # what Intervals.icu counts
    load: Num
    rated: bool


class Signal(Frozen):
    """One sign of fatigue. Two points make a rest day."""
    points: int
    text: str
    alone: bool = False                         # enough by itself to ease a hard session


class Fingerprint(Frozen):
    """The parts of a calendar event that show whether somebody edited it."""
    day: str
    sport: str | None = None
    name: str | None = None
    description: str = ""


class Pushed(Frozen):
    sent: Fingerprint
    stored: Fingerprint                         # as the server returned it


class HealthKind(Frozen):
    how: Literal["mean", "sum", "last"]         # how a day's samples become one number
    low: Num
    high: Num


class HealthDay(Frozen, extra="ignore"):           # a stored file may still have a kind that was dropped
    """One day from Apple Health. Sleep in minutes; weight in the phone's own unit."""
    sleep: Num | None = None
    deep: Num | None = None
    rem: Num | None = None
    core: Num | None = None
    awake: Num | None = None
    hrv: Num | None = None
    resting_hr: Num | None = None
    walking_hr: Num | None = None
    respiration: Num | None = None
    oxygen: Num | None = None
    wrist_temp: Num | None = None
    vo2max: Num | None = None
    weight: Num | None = None
    steps: Num | None = None
    active_energy: Num | None = None
    exercise: Num | None = None
    daylight: Num | None = None


class Sync(Record):
    at: str                                     # the latest one
    sender: str                                 # the network address it came from
    times: int = 1                              # that day; one run of the Shortcut sends several
    saved: bool = False                         # any of them


class State(Record):
    approved: bool = False
    until: Date | None = None
    location: Place | None = None
    settings: Settings = Settings()
    choices: Keyed[Pick] = {}
    added: list[Added] = []
    moves: Keyed[Date] = {}
    impromptu: list[ExtraSport] = []
    lifts: list[LiftLog] = []
    sick: list[Illness] = []
    feel: Keyed[Feel] = {}                      # the morning check-in
    evening: Keyed[Feel] = {}                   # the one at the end of the day
    rests: Keyed[RestDay] = {}
    trips: list[Trip] = []
    tuned: Keyed[Tuned] = {}                    # by day
    checked: Checked | None = None
    pushed: Keyed[Pushed] = {}
    efforts: Keyed[Steady] = {}                 # by activity: its easy minutes, worked out once
    linked: Keyed[Date] = {}                    # planned gym sessions moved to the day their results were logged: where they were
    health: Keyed[HealthDay] = {}
    health_key: str | None = None               # digest of the key on the athlete's phone
    health_at: str | None = None                # when it last sent something
    syncs: list[Sync] = []                      # the latest times the phone's key was used
    health_problems: Keyed[str] = {}            # {kind: what was wrong with it last time}
    phone: Phone | None = None
    shifts: list[Shift] = []
    tests: list[str] = []                       # sessions the athlete added a fatigue test to


# ---------- programme tables ----------

class ProgramWeek(Frozen):
    share: Num                                  # of the combined load, given to running
    miles: Num                                  # long run
    mp: Num                                     # miles at marathon pace inside it
    focus: str                                  # the key run
    vo2_ride: bool                              # is the short ride a hard one?
    stage: Stage                                # gym block
    strides: int = 0                            # short fast strides at the end of the easy run
    long_ride: bool = False                     # a cycling race is near: put most of the riding into one ride


class GymStage(Frozen):
    sets: int
    reps: int
    share: float                                # of the estimated 1-rep max
    change: int                                 # to the number of accessory sets
    purpose: str


class GymSession(Frozen):
    name: str
    exercises: tuple[tuple[str, ...], ...]      # one place per movement, with the exercises that take turns in it
    minutes: int


class Accessory(Frozen):
    label: str
    sets: int
    lo: int
    hi: int
    start: Num | None                           # lb; 0 = bodyweight, None = not known yet, pick by effort
    inc: Num
    unit: str = ""
    hold: bool = False                          # held for seconds instead of repeated


class LiftGoal(Frozen):
    """What to do for one exercise on a given day."""
    sets: int
    lo: int
    hi: int
    weight: Num | None
    step: Num                                   # the usual increase
    unit: str = ""
    hold: bool = False


class Race(Frozen):
    sport: Literal["Run", "Ride"]
    metres: Num

    @property
    def kind(self):
        """The distance it is trained for."""
        if self.sport == "Ride":
            return "long-ride" if self.metres >= 150_000 else "ride"
        return next((k for k, most in (("5k", 7_500), ("10k", 16_000), ("half", 30_000)) if self.metres <= most), "marathon")


class RaceDay(Race):
    """A race with a date, from the calendar or the sign-up form."""
    day: Date
    name: str
    priority: Literal["A", "B", "C"] = "A"
    seconds: Num | None = None                  # the target time

    @property
    def target(self):
        s = round(self.seconds or 0)
        return f"{s // 3600}:{s % 3600 // 60:02}:{s % 60:02}" if s else None


# ---------- the schedule ----------

class Step(Frozen):
    pct: tuple[int, int]                        # of threshold pace or FTP
    seconds: Num = 0
    miles: Num = 0
    cue: str = ""
    free: bool = False                          # all out: the trainer must not hold a target; pct is only a guess for the load

    def __init__(self, pct, seconds=0, **more):
        super().__init__(pct=pct, seconds=seconds, **more)

    @property
    def mid(self):
        return sum(self.pct) / 200


class Workout(Record):
    kind: str
    name: str
    sport: Literal["Run", "Ride", "WeightTraining", "Workout", "Rest"]
    purpose: str
    minutes: int
    load: int = 0                               # comparable with Run/Ride targets; 0 for strength/mobility
    km: Num = 0
    hard: bool = False
    leg_stress: bool = False
    description: str = ""
    indoor: bool | None = None                  # None until a forecast or the athlete decides
    coaching: str = ""
    blocks: list[tuple[int, list[Step]]] = []   # what the description was made from: repeats and their steps
    tested: bool = False                        # holds a fitness test


class FatigueTest(Frozen):
    """The submaximal fatigue test as set up in Intervals.icu for one sport."""
    percent: int = 105                          # of the threshold pace or FTP that workouts use
    seconds: int = 180
    label: str = ""                             # the target in the athlete's units


class Session(Record):
    day: Date
    slot: str                                   # stable per day, forms the idempotency key
    workout: Workout
    origin: Date = Field(default_factory=lambda given: given["day"])      # the day it was first planned for; survives moves
    chosen: bool = False                        # picked by the athlete, so not trimmed to fit
    logged: bool = False                        # gym results recorded: finished, never re-planned

    @property
    def key(self):
        return f"wp:{self.origin}:{self.slot}"


class Week(Frozen):
    start: Date
    phase: str
    recovery: bool
    run_target: Num
    ride_target: Num

    @property
    def target(self):
        return self.run_target + self.ride_target


class Season(Frozen):
    weeks: list[Week]                           # in order
    program: dict[Date, ProgramWeek]            # by Monday
    races: dict[Date, RaceDay]                  # Monday -> the A or B race of that week
    small: list[RaceDay] = []                   # C races, trained through
    source: Literal["plan", "recent"]
    first: Date                                 # Monday of the first week
    targets: list[Week]                         # the weeks as Intervals.icu has them, before fitting them into the available hours

    def stage(self, day):
        """The gym block on a day."""
        week = self.program.get(day - timedelta(day.weekday()))
        return week.stage if week else "volume"


class WeekTotals(Frozen):
    week: Week
    run_km: Num
    run_min: int
    ride_min: int
    strength_min: int
    mobility_min: int
    run_load: int
    ride_load: int
    long_km: Num
    total_min: int


# ---------- from Intervals.icu and Open-Meteo ----------

class Event(Remote):
    id: int | str | None = None
    start_date_local: str
    end_date_local: str | None = None
    category: str = "WORKOUT"
    type: str | None = None
    name: str | None = None
    description: str | None = None
    external_id: str | None = None
    paired_activity_id: str | None = None
    load_target: Num | None = None
    distance: Num | None = None
    moving_time: Num | None = None
    icu_training_load: Num | None = None
    tags: list[str] | None = None
    for_week: bool | None = None
    workout_doc: dict | None = None

    @property
    def day(self):
        return Date.fromisoformat(self.start_date_local[:10])


class NewEvent(Frozen):
    external_id: str
    start_date_local: str
    type: str
    name: str
    description: str
    moving_time: int
    target: Literal["PACE", "POWER", "AUTO"]
    indoor: bool
    category: Literal["WORKOUT"] = "WORKOUT"


class Model(Remote):
    type: str | None = None
    criticalSpeed: Num | None = None
    r2: Num | None = None


class Curve(Remote):
    """The best efforts of a period."""
    end_date_local: str
    paceModels: list[Model] | None = None


class SportInfo(Remote):
    type: str | None = None
    eftp: Num | None = None


class RawActivity(Remote):
    id: int | str
    start_date_local: str
    type: str | None = None
    name: str | None = None
    source: str | None = None
    distance: Num | None = None
    moving_time: Num | None = None
    icu_training_load: Num | None = None
    average_heartrate: Num | None = None
    average_speed: Num | None = None
    gap: Num | None = None                      # grade adjusted speed
    icu_rpe: Num | None = None                  # 1 to 10
    icu_average_watts: Num | None = None
    icu_hr_zone_times: list[Num] | None = None  # seconds
    paired_event_id: int | str | None = None


class Wellness(Remote):
    id: Date
    ctl: Num | None = None
    atl: Num | None = None
    ctlLoad: Num | None = None                  # the day's load; for today it includes what is planned
    hrv: Num | None = None
    hrvSDNN: Num | None = None
    restingHR: Num | None = None
    vo2max: Num | None = None
    sportInfo: list[SportInfo] | None = None


class CategoryLoad(Remote):
    category: str | None = None
    count: int | None = None
    training_load: Num | None = None


class LoadSummary(Remote):
    date: Date | None = None
    training_load: Num | None = None
    byCategory: list[CategoryLoad] | None = None


class SportSettings(Remote):
    types: list[str]
    threshold_pace: Num | None = None
    hr_zones: list[Num] | None = None
    max_hr: Num | None = None
    ftp: Num | None = None
    sft_type: str | None = None
    sft_duration: int | None = None
    sft_target_percent: Num | None = None
    sft_threshold_pace: Num | None = None       # a fixed value, so the test stays the same while fitness changes
    sft_ftp: Num | None = None


class Profile(Remote):
    id: str | None = None
    timezone: str | None = None


class Token(Remote):
    """The answer to an OAuth sign-in."""
    access_token: str | None = Field(None, repr=False)
    scope: str = ""
    athlete: Profile | None = None


class Diff(Record):
    """What a push would change on the calendar."""
    create: list[Session] = []
    update: list[tuple[Event, Session]] = []
    delete: list[Event] = []
    kept: list[str] = []                        # reasons we left something alone
    same: int = 0


class FoundPlace(Remote):
    name: str
    latitude: float
    longitude: float
    timezone: str | None = None
    admin1: str | None = None
    country_code: str | None = None


class Hour(Frozen):
    temp: Num
    prob: Num
    rain: Num
    code: int
    light: int


# ---------- what the page and the API show ----------

class Activity(Frozen):
    id: str
    day: Date
    at: str
    name: str
    sport: str
    minutes: int
    miles: Num
    load: Num | None
    pace: str | None
    hr: Num | None
    watts: Num | None
    event: int | str | None


class Card(Frozen):
    done: Activity | None
    key: str
    day: Date
    slot: str
    name: str
    sport: str
    kind: str
    minutes: int
    miles: Num
    load: Num
    hard: bool
    indoor: bool | None
    chosen: bool
    logged: bool
    description: str
    test: Literal["can", "added"] | None        # the fatigue test: could be added, or was
    harder: str | None = None                   # why it was stepped up, while that can be undone
    trip: str | None = None                     # what a trip did to it


class DayWeather(Frozen):
    day: Date
    low: int
    high: int
    rain: Num
    run: str
    ride: str


class LiftView(Frozen):
    label: str
    group: str
    next: str


class Option(Frozen):
    id: str
    about: str


class SettingsView(Frozen):
    days: Days
    gym: tuple[GymDay, ...]
    start_hours: Num
    max_hours: Num
    goal: Goal | None
    race_day: Date | None
    run_hours: Num | None
    ride_hours: Num | None
    avoid: tuple[Avoid, ...]
    injuries: str
    lifts: dict[str, float]
    city: str | None


class RaceView(Frozen):
    day: Date
    name: str
    priority: str
    target: str | None
    about: str                                  # how the plan treats it


Status = Literal["good", "warn", "bad", "fresh", "info", "idle"]


class Ring(Frozen):
    value: str
    share: float = Field(ge=0, le=1)
    state: Status
    word: str
    note: str


class Vital(Frozen):
    value: Num | None
    unit: str
    state: Status
    word: str
    day: Date | None = None
    base: Num | None = None


class DashDay(Frozen):
    day: Date
    fitness: Num | None = None
    fatigue: Num | None = None
    form: Num | None = None
    load: Num | None = None
    hrv: Num | None = None
    hrv_week: Num | None = None                 # mean of the last seven days
    resting_hr: Num | None = None
    sleep: Num | None = None
    deep: Num | None = None
    rem: Num | None = None
    core: Num | None = None
    awake: Num | None = None
    recovery: int | None = None


class DashWeek(Frozen):
    start: Date
    run: Num
    ride: Num
    target: Num | None                          # of running and riding together


class Dial(Frozen):
    """One number of the status row."""
    title: str
    value: str
    share: Num                                  # 0 to 1 of the dial
    state: Status
    word: str
    note: str = ""


class Point(Frozen):
    day: Date
    value: Num


class EasyPoint(Frozen):
    day: Date
    hr: Num                                     # at the reference effort
    raw: Num                                    # as recorded
    work: Num
    minutes: int


class SportProgress(Frozen):
    """Threshold in m/s or W, and heart rate at one easy effort."""
    now: Num | None
    before: Num | None                          # about three months ago
    change: Num | None                          # %
    state: Status
    word: str
    low: Num | None
    best: Num | None
    setting: Num | None                         # what Intervals.icu works out the zones from
    goal: Num | None                            # what the race target needs
    history: list[Point]
    reference: Num | None
    easy: list[EasyPoint]
    easy_now: Num | None
    easy_slope: Num | None                      # beats per 30 days
    easy_line: list[Num]
    easy_state: Status
    easy_word: str
    drift: Num | None
    drift_day: Date | None


class RaceOutlook(Frozen):
    """Times in seconds."""
    name: str
    day: Date
    days: int
    target: Num | None
    likely: int
    best: int
    worst: int
    need: Num | None                            # threshold in m/s for the target
    state: Status
    word: str


class Progress(Frozen):
    run: SportProgress | None = None
    ride: SportProgress | None = None
    race: RaceOutlook | None = None


class Dashboard(Frozen):
    recovery: Ring
    strain: Ring
    form: Ring
    alert: str | None
    days: list[DashDay]
    ahead: list[DashDay]                        # if the plan is followed
    weeks: list[DashWeek]
    zones: list[int]                            # minutes in each heart rate zone, last four weeks
    zones_from: int                             # activities with heart rate zones
    zones_of: int
    resting_hr: Vital
    hrv: Vital
    ramp: Vital
    dials: list[Dial] = []
    progress: Progress = Progress()


class View(Frozen):
    today: Date
    until: Date
    approved: bool
    place: str
    fitness: Num | None
    fatigue: Num | None
    form: Num | None
    vo2max: Num | None
    actual: dict[Date, Num]
    weather: list[DayWeather]
    sessions: list[Card]
    unplanned: list[Activity]
    notes: list[str]
    rests: dict[Date, RestDay]
    trips: list[Trip] = []
    eased: dict[Date, str] = {}                 # days after a flight, and why nothing is hard
    shift: str | None = None                    # what the phone's move means, while it lasts
    phone: Phone | None = None
    forecast: dict[Date, int]                   # form going into the coming days, % of fitness, gym included
    feel: Feel | None
    evening_day: Date | None                    # the day an evening check-in is for, while it is time for one
    evening: Feel | None
    feel_about: str                             # what the evening says next to the morning
    signals: list[str]
    checked: Checked | None = None
    dash: Dashboard
    health_day: Date | None
    health: HealthDay | None                    # the last night
    health_at: str | None
    syncs: list[Sync]
    health_problems: dict[str, str]
    health_key: bool                            # may a phone send Apple Health data?
    stage: Stage
    stage_about: str
    impromptu: list[ExtraSport]
    sick: list[Illness]
    lift_log: list[LiftLog]
    lifts: dict[str, LiftView]
    options: list[Option]
    source: Literal["plan", "recent"]
    races: list[RaceView] = []
    can_run: bool
    signed_up: bool
    settings: SettingsView


class TripPlan(Frozen):
    """What saving a trip would do."""
    moved: list[str]
    easier: list[str]
    left_out: list[str]
    kept: list[str]                             # the athlete's own choices during the trip
    mine: list[str]                             # moved by hand in the same weeks, so left alone
    races: list[str]
    later: bool                                 # part of it is not published yet


class PlannedEvent(Frozen):
    id: int | str
    day: Date
    name: str
    sport: str
    category: str
    minutes: int
    miles: Num
    load: Num | None
    description: str
    done: bool


class CalendarView(Frozen):
    planned: list[PlannedEvent]
    done: list[Activity]


class GymLine(Frozen):
    exercise: str
    label: str
    group: str
    text: str
    logged: LiftLog | None                      # that day
    last: LiftLog | None                        # the time before
    goal: LiftGoal
    planned: bool                               # part of the session, not added by the athlete


class SeasonWeek(Frozen):
    week: Date
    phase: str
    recovery: bool
    target: Num
    planned: Num
    run_miles: Num
    long_miles: Num
    run_h: Num
    ride_h: Num
    gym_h: Num
    mobility_h: Num
    total_h: Num


class Counts(Frozen):
    create: int = 0
    update: int = 0
    remove: int = 0
    same: int = 0


class Outcome(Record):
    message: str = ""
    notes: list[str] = []                       # what else changed because of it
    warnings: list[str] = []
    kept: list[str] = []                        # calendar events left alone
    counts: Counts = Counts()
    problems: list[str] = []
    written: bool = False


# ---------- what the page and the API send ----------

class Entry(Frozen):
    """The results of one exercise."""
    sets: list[LiftSet] = Field(min_length=1)
    rpe: float | None = Field(None, ge=1, le=10)


class DraftSet(Record):
    """A set being typed on the Gym tab."""
    _pairs = model_validator(mode="before")(_pair)
    weight: float | None = None
    reps: int | None = None


class Draft(Record):
    sets: list[DraftSet]
    rpe: float | None = None


class Hard(Frozen):
    """A recent hard set, to estimate a maximum from."""
    weight: float = Field(ge=5, le=1000)
    reps: int = Field(ge=1, le=20)


class SignUp(Frozen):
    """The sign-up form, also used to change the answers later.

    City, goal and current hours are needed the first time. What is left out later stays as it was.
    """
    days: Days
    gym: list[GymDay]
    start_hours: float = Field(ge=2, le=25)
    max_hours: float = Field(ge=2, le=25)
    city: str | Place | None = None             # a name to look up, or a place picked from the suggestions
    goal: Goal | None = None
    race_day: Date | None = None
    run_hours: Hours | None = None              # a normal week now; 0 leaves the sport out
    ride_hours: Hours | None = None
    avoid: list[Avoid] = []
    injuries: str = Field("", max_length=500)
    lifts: dict[Literal["bench", "deadlift", "squat"], Hard] = {}

    @model_validator(mode="after")
    def hours_grow(self):
        if self.start_hours > self.max_hours:
            raise ValueError("The hours a week now cannot be more than the hours at most")
        return self
