"""Idempotent push of sessions to the calendar.

Only events carrying our external_id prefix are ever touched. Events the athlete edited or
deleted in Intervals.icu are left as they are: the calendar is theirs.
"""
from datetime import timedelta

from .models import Diff, Fingerprint, NewEvent, Pushed

PREFIX = "wp:"
RESULTS = "\n\nWHAT I DID\n"


def body(s, at="00:00"):
    w = s.workout
    return NewEvent(external_id=s.key, start_date_local=f"{s.day}T{at}:00", type=w.sport, name=w.name, description=w.description,
                    moving_time=w.minutes * 60, target={"Run": "PACE", "Ride": "POWER"}.get(w.sport, "AUTO"), indoor=bool(w.indoor))


def timed(s, now):
    """The event to write. A run or ride for today gets a start time about an hour from now:
    Wahoo may ignore same-day workouts whose start time is missing or has passed."""
    if now and s.day == now.date() and s.workout.sport in ("Run", "Ride"):
        start = min(now + timedelta(hours=1), now.replace(hour=23, minute=55))
        return body(s, f"{start:%H}:{start.minute // 5 * 5:02}")
    return body(s)


def fingerprint(e):
    return Fingerprint(day=e.start_date_local[:10], sport=e.type, name=e.name, description=(e.description or "").strip())


def diff(sessions, events, pushed, today):
    """pushed: {external_id: Pushed}, what earlier pushes left behind."""
    d = Diff()
    remote = {}
    for e in events:
        key = e.external_id or ""
        if key.startswith(PREFIX):
            if key in remote:
                d.kept.append(f"{key}: duplicate on the calendar, not touching either")
            remote[key] = e
    cleared = {k for k, p in pushed.items() if RESULTS in p.sent.description}         # if past and no longer logged: take the results out
    wanted = {s.key: s for s in sessions if (s.day >= today or s.logged or s.key in cleared) and s.workout.sport != "Rest"}
    for key, s in wanted.items():
        e, prev, new = remote.get(key), pushed.get(key), fingerprint(body(s))
        if e is None:
            if prev:
                d.kept.append(f"{key}: you deleted it on the calendar")
            else:
                d.create.append(s)
        elif prev and fingerprint(e) != prev.stored:
            d.kept.append(f"{key}: you edited it on the calendar")
        elif prev and prev.sent == new:
            d.same += 1
        elif not prev and fingerprint(e) == new:
            d.same += 1
        elif e.paired_activity_id and not s.logged:
            d.kept.append(f"{key}: already completed")
        else:
            d.update.append((e, s))
    for key, e in remote.items():
        if key in wanted or e.day < today:
            continue
        prev = pushed.get(key)
        if prev and fingerprint(e) == prev.stored:
            d.delete.append(e)
        else:
            d.kept.append(f"{key}: no longer planned, but edited or unknown, so left alone")
    return d


def verify(session, event):
    """Return problems with what the server stored."""
    w, out = session.workout, []
    if event.external_id != session.key:
        out.append("external_id was not stored")
    if event.day != session.day or event.type != w.sport:
        out.append("date or sport differs")
    if w.sport in ("Run", "Ride"):
        if not (event.workout_doc or {}).get("steps"):
            out.append("steps were not parsed")
        got = (event.moving_time or 0) / 60
        if abs(got - w.minutes) > max(4, w.minutes * 0.06):
            out.append(f"duration {got:.0f} min, expected {w.minutes}")
    else:
        if (event.workout_doc or {}).get("steps"):
            out.append("exercise text was parsed as endurance steps")
        if event.icu_training_load:
            out.append(f"load {event.icu_training_load} left over from another sport")
    return out


def apply(client, d, state, save, now=None):
    """Create, update and delete, saving after each call so an interrupted run resumes cleanly. Returns the problems found."""
    out = []

    def record(s, e):
        state.pushed[s.key] = Pushed(sent=fingerprint(body(s)), stored=fingerprint(e))
        save()
        problems = [f"{s.key}: {p}" for p in verify(s, e)]
        out.extend(problems)
        return problems

    for i, s in enumerate(sorted(d.create, key=lambda s: (s.workout.sport not in ("Run", "Ride"), s.day))):
        if record(s, client.create_event(timed(s, now))) and i == 0:     # canary: the first structured workout must be stored correctly
            return [*out, "stopped after the first event; nothing else was written"]
    for e, s in d.update:
        if e.type == s.workout.sport:
            stored = client.update_event(e.id, timed(s, now))
        else:       # the server keeps the old sport's load on an updated event, so replace it
            client.delete_event(e.id)
            state.pushed.pop(s.key, None)
            save()
            stored = client.create_event(timed(s, now))
        record(s, stored)
    for e in d.delete:
        client.delete_event(e.id)
        state.pushed.pop(e.external_id, None)
        save()
    return out
