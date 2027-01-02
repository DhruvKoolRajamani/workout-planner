"""Apple Health, sent by a Shortcut on the athlete's iPhone. Only the phone can read it, so the phone sends and the planner never asks.

The Shortcut does no work: it sends one text with a heading per kind of data, below it every start date, for sleep also every end date,
and then every value, one per line. Anything that needs thought happens here.
"""
import hmac
import re
import secrets
from datetime import datetime, time, timedelta
from hashlib import sha256
from statistics import mean
from zoneinfo import ZoneInfo

from . import state, travel
from .config import athlete_config, login
from .models import HealthDay, HealthKind, Phone, Sync, Wellness

STAMP = re.compile(r"\b\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:?\d\d)")
KEEP = 400                                      # days
SETTLED = 31                                    # days after which a stored value can no longer be replaced, so a stolen key cannot rewrite the past
SYNCS = 20                                      # uses of the key to remember, one a day for each sender
# What a heading may be: (kind, lowest and highest believable value of a day)
KINDS = {
    "hrv": HealthKind(how="mean", low=3, high=300), "resting_hr": HealthKind(how="mean", low=25, high=130),
    "walking_hr": HealthKind(how="mean", low=40, high=200), "respiration": HealthKind(how="mean", low=4, high=60),
    "oxygen": HealthKind(how="mean", low=50, high=100), "wrist_temp": HealthKind(how="mean", low=25, high=45),
    "vo2max": HealthKind(how="last", low=10, high=100), "weight": HealthKind(how="last", low=20, high=900),
    "steps": HealthKind(how="sum", low=0, high=200_000),
    "active_energy": HealthKind(how="sum", low=0, high=20_000), "exercise": HealthKind(how="sum", low=0, high=1440),
    "daylight": HealthKind(how="sum", low=0, high=1440)}
# The names the Health app uses work as headings too.
NAMES = {"heart rate variability": "hrv", "resting heart rate": "resting_hr", "walking heart rate average": "walking_hr", "respiratory rate": "respiration",
         "blood oxygen": "oxygen", "oxygen saturation": "oxygen", "wrist temperature": "wrist_temp", "cardio fitness": "vo2max", "vo2 max": "vo2max",
         "step count": "steps", "active energy": "active_energy", "active calories": "active_energy", "exercise time": "exercise", "exercise minutes": "exercise",
         "time in daylight": "daylight", "sleep analysis": "sleep"} | {k.replace("_", " "): k for k in KINDS} | {"sleep": "sleep"}
STAGES = {"core": "core", "deep": "deep", "rem": "rem", "asleep": None, "unspecified": None, "awake": "awake", "in bed": "bed", "inbed": "bed",
          "0": "bed", "1": None, "2": "awake", "3": "core", "4": "deep", "5": "rem"}     # some phones send the number instead
DATES = ("%b %d, %Y at %I:%M %p", "%b %d, %Y at %H:%M", "%d %b %Y at %H:%M", "%d %b %Y at %I:%M %p", "%b %d, %Y, %I:%M %p", "%d %b %Y, %H:%M", "%b %d, %Y", "%d %b %Y")


class Unreadable(Exception):
    """Something in the text makes no sense; the message is shown on the phone."""


# ---------- the phone's key ----------

def _digest(key):
    return sha256(key.encode()).hexdigest()


def new_key(athlete):
    """A key that can only add Health data. It is shown once, and replaces an earlier one."""
    key = f"{athlete}.{secrets.token_urlsafe(24)}"
    with state.locked(athlete):
        s = state.load(athlete)
        s.health_key = _digest(key)
        state.save(athlete, s)
    return key


def forget(athlete):
    """Remove the key and everything the phone sent."""
    with state.locked(athlete):
        s = state.load(athlete)
        s.health_key = s.health_at = None
        s.health, s.health_problems, s.phone, s.shifts, s.syncs = {}, {}, None, [], []
        state.save(athlete, s)


def whose(header):
    """The athlete a phone's key belongs to, or None."""
    key = header.removeprefix("Bearer ").strip()
    athlete = key.partition(".")[0]
    if not header.startswith("Bearer ") or not login(athlete).secret:
        return None
    known = state.current(athlete).health_key
    return athlete if known and hmac.compare_digest(_digest(key), known) else None


# ---------- reading the text ----------

def moment(text, tz):
    text = re.sub(r"\s+", " ", text)            # iOS puts narrow spaces before AM and PM
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        for form in DATES:
            try:
                when = datetime.strptime(text, form)
                break
            except ValueError:
                pass
        else:
            raise Unreadable(f"'{text[:40]}' is not a date. Set the date format to ISO 8601 with the time")
    if not 2000 <= when.year <= 2100:
        raise Unreadable(f"'{text[:40]}' is not a believable date")
    return when.astimezone(tz) if when.tzinfo else when.replace(tzinfo=tz)


def number(text, kind):
    found = re.match(r"-?[\d.,]+", text)
    if not found:
        raise Unreadable(f"'{text[:40]}' is not a number")
    raw = found[0].rstrip(".,")
    if "." in raw or KINDS[kind].how == "sum" and re.fullmatch(r"\d{1,3}(,\d{3})+", raw):
        raw = raw.replace(",", "")
    try:
        x = float(raw.replace(",", "."))
    except ValueError:
        raise Unreadable(f"'{text[:40]}' is not a number")
    if kind == "oxygen" and 0 < x <= 1:
        x *= 100
    return (x - 32) / 1.8 if kind == "wrist_temp" and x > 50 else x


def stamp(text):
    """A date with its time zone, or None if there is no such moment or zone."""
    try:
        when = datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", text))
    except ValueError:
        return None
    return when if 2000 <= when.year <= 2100 and abs(when.utcoffset()) <= timedelta(hours=14) else None


def whereabouts(text, tz):
    """(the text without its location, the phone's whereabouts or None, what was wrong with the location).

    Each date carries the phone's own time zone, so that is known even if the phone does not say where it is."""
    place, rest, here = [], [], False
    for line in text.splitlines():
        word = line.strip().lower().rstrip(":")
        here = word == "location" or here and NAMES.get(word.replace("_", " ")) is None
        (place if here else rest).append(line)
    newest = max(filter(None, map(stamp, STAMP.findall(text))), default=None)
    lat = lon = problem = None
    if cells := [c.strip() for line in place[1:] for c in line.split("|") if c.strip()]:
        try:
            lat, lon = (round(float(c.replace(",", ".")), 1) for c in cells[-2:])
            if len(cells) != 3 or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
        except ValueError:
            lat = lon = None
            problem = "The line has to be: date | latitude | longitude."
    elif place:
        problem = "Nothing arrived. Allow Shortcuts to use your location."
    phone = newest and Phone(day=datetime.now(tz).date(), offset=round(newest.utcoffset().total_seconds() / 60), lat=lat, lon=lon,
                             placed=datetime.now(tz).date() if lat is not None else None)
    return "\n".join(rest), phone, bool(place), problem


def travelled(s, phone):
    """Remember where the phone is, and ease the days after a long journey."""
    old = s.phone
    if old and phone.lat is None:
        phone = phone.model_copy(update={"lat": old.lat, "lon": old.lon, "placed": old.placed})
    if old and old.day <= phone.day:
        s.shifts = [x for x in travel.arrive(old, phone, s.shifts) if x.first > phone.day - timedelta(60)]
    s.phone = phone


def sections(text):
    """{kind: its lines}"""
    out, lines = {}, None
    for line in filter(None, (x.strip() for x in text.splitlines())):
        kind = NAMES.get(line.lower().rstrip(":").replace("_", " "))
        if kind:
            lines = out.setdefault(kind, [])
        elif lines is None:
            raise Unreadable(f"The text has to start with a heading such as hrv, not '{line[:40]}'")
        else:
            lines.append(line)
    return out


def columns(lines, n):
    """Whole lists below each other, or one line per sample: start | end | value."""
    if lines and all("|" in x for x in lines):
        rows = [[c.strip() for c in x.split("|")] for x in lines]
        if any(len(r) != n or not all(r) for r in rows):
            raise Unreadable(f"Every line needs {n} parts")
        return list(zip(*rows))
    size, rest = divmod(len(lines), n)
    if rest:
        raise Unreadable(f"{len(lines)} lines do not split into {n} equal lists")
    return [lines[i * size:(i + 1) * size] for i in range(n)]


def minutes(spans):
    """Time covered by any of them: a watch and a phone may both have recorded the same night."""
    total, end = timedelta(0), None
    for a, b in sorted(spans):
        if end is None or a > end:
            total, end = total + (b - a), b
        elif b > end:
            total, end = total + (b - end), b
    return round(total.total_seconds() / 60)


def nights(lines, tz):
    """({day: {field: minutes}}, the spans asleep). A night belongs to the day you wake up on."""
    found, asleep = {}, []
    for a, b, stage in zip(*columns(lines, 3)):
        a, b, name = moment(a, tz), moment(b, tz), stage.lower().replace("asleep ", "").strip("() ")
        if name not in STAGES:
            raise Unreadable(f"'{stage[:40]}' is not a stage of sleep")
        if not timedelta(0) <= b - a <= timedelta(hours=24):
            raise Unreadable("A stretch of sleep ends before it starts or lasts over a day")
        kind, night = STAGES[name], found.setdefault((b + timedelta(hours=6)).date(), {})
        if kind == "bed":
            continue
        if kind:
            night.setdefault(kind, []).append((a, b))
        if kind != "awake":
            night.setdefault("sleep", []).append((a, b))
            asleep.append((a, b))
    return {d: {k: minutes(v) for k, v in night.items()} for d, night in found.items() if "sleep" in night}, asleep


def daily(kind, lines, tz, asleep):
    """{day: value, or None to clear it}. HRV counts only while asleep when there is sleep data: by day it follows coffee and stairs more than recovery."""
    out = {}
    dates, values = columns(lines, 2)
    rows = sorted((moment(d, tz), number(v, kind)) for d, v in zip(dates, values))
    if kind == "hrv" and asleep:
        awake = {d.date() for d, v in rows}
        rows = [(d + timedelta(hours=6), v) for d, v in rows if any(a <= d <= b for a, b in asleep)]
        out = {d: None for d in awake - {d.date() for d, v in rows}}      # clears what was stored before there was sleep data
    by = {}
    for d, v in rows:
        by.setdefault(d.date(), []).append(v)
    rule = KINDS[kind]
    for d, v in by.items():
        out[d] = x = sum(v) if rule.how == "sum" else v[-1] if rule.how == "last" else mean(v)
        if not rule.low <= x <= rule.high:
            raise Unreadable(f"{x:.6g} on {d} cannot be right")
    return out


def read(text, tz):
    """({day: {field: value}}, {kind: days}, {kind: problem}). One bad kind does not stop the others."""
    found, counts, problems, asleep = {}, {}, {}, []
    parts = sections(text)
    for kind in sorted(parts, key=lambda k: k != "sleep"):       # HRV needs to know when you slept
        try:
            if kind == "sleep":
                days, asleep = nights(parts[kind], tz)
            else:
                days = {d: {kind: v and round(v, 1)} for d, v in daily(kind, parts[kind], tz, asleep).items()}
        except Unreadable as e:
            problems[kind] = f"{e}."
            continue
        counts[kind] = sum(v is not None for values in days.values() for v in list(values.values())[:1])
        for d, values in days.items():
            found.setdefault(d, {}).update(values)
    return found, counts, problems


# ---------- storing ----------

def merge(old, found, today):
    """The first day of what was sent is cut off by the Shortcut's time window, so it never replaces what is stored."""
    first = {}
    for d in sorted(found):
        for k in found[d]:
            first.setdefault(k, d)
    out = {k: v for k, v in old.items() if k >= str(today - timedelta(KEEP))}
    for d, values in found.items():
        if not today - timedelta(KEEP) <= d <= today + timedelta(1):
            continue
        have = out.get(str(d), HealthDay())
        fixed = d < today - timedelta(SETTLED)
        out[str(d)] = have.model_copy(update={k: v for k, v in values.items() if getattr(have, k) is None or not fixed and (v is None or d != first[k])})
    return dict(sorted(out.items()))


def receive(athlete, text, sender="unknown"):
    """(what to show on the phone, did anything arrive?) Every use of the key is remembered, so the athlete can see one that is not theirs."""
    with state.locked(athlete):
        message, saved = _receive(athlete, text)
        s = state.load(athlete)
        now = f"{datetime.now(ZoneInfo(athlete_config(s.settings).athlete.timezone)):%Y-%m-%d %H:%M}"
        same = next((x for x in s.syncs if x.sender == sender and x.at[:10] == now[:10]), None) or Sync(at=now, sender=sender, times=0)
        s.syncs = [*(x for x in s.syncs if x is not same), same.model_copy(update={"at": now, "times": same.times + 1, "saved": same.saved or saved})][-SYNCS:]
        state.save(athlete, s)
    return message, saved


def _receive(athlete, text):
    s = state.load(athlete)
    tz = ZoneInfo(athlete_config(s.settings).athlete.timezone)
    now = datetime.now(tz)
    try:
        text, phone, asked, lost = whereabouts(text, tz)
        found, counts, problems = read(text, tz) if text.strip() or not asked else ({}, {}, {})
    except Unreadable as e:
        return f"Not saved. {e}.", False
    empty = [k for k, n in counts.items() if not n]
    s.health_problems = {k: v for k, v in s.health_problems.items() if k not in counts} | problems | {k: "Nothing arrived." for k in empty}
    if asked:
        s.health_problems.pop("location", None)
    if lost:
        problems["location"] = s.health_problems["location"] = lost
    if phone and (found or asked and not lost):
        travelled(s, phone)
    if found:
        s.health = merge(s.health, found, now.date())
        s.health_at = f"{now:%Y-%m-%d %H:%M}"
    state.save(athlete, s)
    kept = [f"{k} {n} days" for k, n in counts.items() if n] + ["location"] * (asked and not lost and phone is not None)
    lines = ["Saved: " + ", ".join(kept) + "." if kept else "Nothing was saved."]
    lines += [f"Empty: {', '.join(empty)}. The phone may have been locked, or Shortcuts may not read it."] if empty else []
    return "\n".join(lines + [f"{k}: {v}" for k, v in problems.items()]), bool(kept)


def fill(wellness, health):
    """Wellness from Intervals.icu, with what it lacks taken from Apple Health."""
    rows = {r.id: r for r in wellness}
    for key, h in health.items():
        r = rows.get(datetime.fromisoformat(key).date()) or Wellness(id=key)
        mine = {"hrvSDNN": h.hrv, "restingHR": h.resting_hr, "vo2max": h.vo2max}
        rows[r.id] = r.model_copy(update={k: v for k, v in mine.items() if v and getattr(r, k) is None})
    return sorted(rows.values(), key=lambda r: r.id)


def address(web, origin):
    """Where the phone sends to: the public name if there is one, as the phone is not always at home."""
    return (f"https://{web.public}" if web.public else f"https://{web.domain}:{web.https_port}" if web.domain else origin.rstrip("/")) + "/apple-health"


def latest(health, today):
    """Last night or the newest day before it, if it is recent."""
    return next(((d, h) for d, h in sorted(health.items(), reverse=True) if h.sleep and d >= str(today - timedelta(2))), (None, None))
