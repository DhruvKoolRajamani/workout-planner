"""Sign in with an Intervals.icu athlete ID and API key, or through Intervals.icu (OAuth with PKCE; it also offers Strava).

Anyone who proves their own athlete ID gets a planner of their own. The key or token is kept in data/logins, readable by the
server's user only and apart from the training data.
"""
import base64
import hmac
import os
import secrets
from datetime import datetime, timedelta
from hashlib import sha256
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from .client import BASE, Intervals
from . import state as st
from .config import load_config, login, login_path
from .models import Login, Profile, Settings, SignInAttempt, State, Token

SITE = "https://intervals.icu"
SCOPES = ("ACTIVITY:READ", "WELLNESS:READ", "CALENDAR:WRITE", "SETTINGS:READ")


class Denied(Exception):
    """Sign-in failed, with a reason fit to show."""


def invited(env, athlete_id):
    if not env.welcomes(athlete_id):
        raise Denied("This planner is private. Ask its owner to add your athlete ID.")


def welcome(athlete_id, timezone):
    """Give a new athlete an empty planner that starts today. Nothing reaches their calendar until they press Upload."""
    with st.locked(athlete_id):
        if athlete_id in st.athletes():
            return
        try:
            now = datetime.now(ZoneInfo(timezone))
        except (TypeError, ValueError, OSError):
            timezone = load_config().athlete.timezone
            now = datetime.now(ZoneInfo(timezone))
        today = now.date()
        st.save(athlete_id, State(until=today + timedelta(13 - today.weekday()), settings=Settings(timezone=timezone, publish_from=today)))


def with_key(env, athlete_id, key):
    """Ask Intervals.icu whose key this is. Athlete 0 means the key's own; being able to read an athlete proves nothing."""
    athlete_id, key = athlete_id.strip().lower(), key.strip()
    try:
        r = requests.get(f"{BASE}/athlete/0", auth=("API_KEY", key.encode()), timeout=30)
        profile = Profile(**r.json()) if r.ok else Profile()
    except (requests.RequestException, ValueError):
        raise Denied("Could not reach Intervals.icu. Please try again.")
    if not r.ok and r.status_code not in (401, 403):
        raise Denied(f"Intervals.icu could not check the key (HTTP {r.status_code}). Please try again.")
    if not profile.id or profile.id != athlete_id:
        raise Denied("That athlete ID and API key do not match.")
    invited(env, athlete_id)
    welcome(athlete_id, profile.timezone)
    store(athlete_id, Login(api_key=key))
    return athlete_id


def begin(env, redirect):
    """The page to send the browser to, and what to remember until it comes back."""
    keep = SignInAttempt(state=secrets.token_urlsafe(24), verifier=secrets.token_urlsafe(48), redirect=redirect)
    challenge = base64.urlsafe_b64encode(sha256(keep.verifier.encode()).digest()).rstrip(b"=").decode()
    query = {"client_id": env.intervals_client_id, "redirect_uri": redirect, "scope": ",".join(SCOPES), "state": keep.state,
             "code_challenge": challenge, "code_challenge_method": "S256"}
    return f"{SITE}/oauth/authorize?{urlencode(query)}", keep


def complete(env, keep, params):
    """Exchange the code, check whose account it is and that the token can do the job, then store it."""
    if not keep or not hmac.compare_digest(keep.state.encode(), params.get("state", "").encode()):
        raise Denied("That sign-in expired or was started in another browser. Please try again.")
    if params.get("error") or not params.get("code"):
        raise Denied("Intervals.icu did not grant access.")
    try:
        r = requests.post(f"{SITE}/api/oauth/token", timeout=30, data={
            "client_id": env.intervals_client_id, "client_secret": env.intervals_client_secret, "code": params["code"],
            "redirect_uri": keep.redirect, "code_verifier": keep.verifier})
        got = Token(**r.json()) if r.ok else Token()
    except (requests.RequestException, ValueError):
        raise Denied("Could not reach Intervals.icu. Please try again.")
    if not got.access_token:
        raise Denied(f"Intervals.icu refused the sign-in (HTTP {r.status_code}).")
    athlete_id = got.athlete and got.athlete.id
    if not athlete_id:
        raise Denied("Intervals.icu did not say whose account this is.")
    invited(env, athlete_id)
    granted = {s.strip() for s in got.scope.split(",")}
    if missing := [s for s in SCOPES if s not in granted and s.replace("READ", "WRITE") not in granted]:
        raise Denied("Please leave every permission ticked. Missing: " + ", ".join(missing))
    client, today = Intervals(athlete_id, got.access_token, bearer=True), datetime.now().date()
    try:
        for read in (client.events, client.activities, client.wellness, client.summary):
            read(today, today)
        client.sport_settings()
        timezone = client.profile().timezone
    except Exception as e:
        raise Denied(f"Signed in, but Intervals.icu did not let the planner read your data: {e}")
    welcome(athlete_id, timezone)
    store(athlete_id, login(athlete_id).model_copy(update={"access_token": got.access_token}))
    return athlete_id


def store(athlete_id, who):
    path = login_path(athlete_id)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(who.model_dump_json(exclude_none=True))
    os.replace(tmp, path)
