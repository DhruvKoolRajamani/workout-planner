"""Open-Meteo forecast (free, no key) and the indoor/outdoor decision."""
import math
from datetime import date, datetime

import requests

from .models import FoundPlace, Hour, Place

DRY = {0: "clear", 1: "mostly sunny", 2: "partly cloudy", 3: "overcast"}


def forecast(lat, lon, tz):
    r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=20, params={
        "latitude": round(lat, 2), "longitude": round(lon, 2), "timezone": tz, "forecast_days": 7,
        "hourly": "temperature_2m,precipitation_probability,precipitation,weather_code,is_day"})
    r.raise_for_status()
    h, out = r.json()["hourly"], {}
    for t, temp, prob, rain, code, light in zip(*(h[k] for k in (
            "time", "temperature_2m", "precipitation_probability", "precipitation", "weather_code", "is_day"))):
        if temp is None or code is None:
            continue
        when = datetime.fromisoformat(t)
        out.setdefault(when.date(), {})[when.hour] = Hour(temp=temp, prob=prob or 0, rain=rain or 0, code=code, light=light)
    return out


def search(text, count=8):
    """Places whose name or postcode starts like this, best match first."""
    r = requests.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": text, "count": count}, timeout=20)
    r.raise_for_status()
    found = {}
    for p in (FoundPlace(**x) for x in r.json().get("results") or []):
        name = ", ".join(x for x in (p.name, p.admin1, p.country_code) if x)
        found.setdefault(name, Place(name=name, lat=p.latitude, lon=p.longitude, tz=p.timezone))
    return list(found.values())


def geocode(name):
    found = search(name, 1)
    if not found:
        raise ValueError(f"No place called {name!r} found")
    return found[0]


def objection(hour, rule):
    """Why this hour is not acceptable, or None."""
    if hour.rain > 0 or hour.prob > rule.max_rain_chance or hour.code not in DRY:
        return "rain or snow likely"
    if hour.temp < rule.min_c:
        return f"below {rule.min_c} C"
    if hour.temp > rule.max_c:
        return f"above {rule.max_c} C"
    if not hour.light:
        return "dark"
    if rule.sunny_only and hour.code > 2:
        return "overcast, not sunny"
    return None


def decide(sport, minutes, day, days, cfg, now=None):
    """Return (indoor, explanation), or None when there is no forecast for that day."""
    hours = days.get(day)
    if not hours:
        return None
    rule = getattr(cfg.weather, sport.lower())
    season = "winter" if day.month in cfg.weather.winter_months else "summer"
    first, last = getattr(rule, f"{season}_window")
    if now and now.date() == day:
        first = max(first, now.hour + (now.minute > 30))
    need = max(1, math.ceil(minutes / 60 - 0.1))
    good, why = [], {}
    for start in range(first, last - need + 1):
        block = [hours.get(h) for h in range(start, start + need)]
        if None in block:
            continue
        bad = [o for h in block if (o := objection(h, rule))]
        if bad:
            why[bad[0]] = why.get(bad[0], 0) + 1
        else:
            good.append((abs(sum(h.temp for h in block) / need - 14), start, block))
    if good:
        _, start, block = min(good, key=lambda g: g[:2])
        sky = DRY[max(h.code for h in block)]
        return False, f"Outdoors, best start about {start}:00 ({block[0].temp:.0f} C, {sky})"
    if not why:
        return True, "Indoors: not enough daylight left in your usual window"
    return True, f"Indoors: {max(why, key=why.get)}"
