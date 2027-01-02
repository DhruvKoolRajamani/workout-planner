"""The always-on backend: FastAPI routes, sign-in, and the calls the web page shares with them."""
import argparse
import asyncio
import base64
import hmac
import html
import json
import secrets
from ipaddress import ip_address, ip_network
import threading
import time
from datetime import date as Date, timedelta
from hashlib import sha256
from typing import Annotated, Any
from urllib.parse import parse_qs

import uvicorn
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from . import actions as do
from . import advisories, health, progress, shortcut, signin, state, tls
from .app import App
from .client import Intervals
from .config import ROOT, athlete_config, athlete_today, credentials, load_config, login, read_env
from .models import Entry, Feel, Frozen, GymDay, SignInAttempt, SignUp, Steady, TripForm
from .state import locked


def with_intervals(env):
    """Is the button that signs in through Intervals.icu set up?"""
    return bool(env.intervals_client_id and env.intervals_client_secret)


# ---------- calling the planner ----------

def perform(athlete, action, *args, **kwargs):
    """Run one change on fresh data, never two at once for the same athlete."""
    try:
        with locked(athlete):
            return action(App(athlete), *args, **kwargs)
    except SystemExit as e:          # missing credentials or settings must not stop the service
        raise RuntimeError(str(e))


def read(athlete, query, *args):
    try:
        return query(App(athlete), *args)
    except SystemExit as e:
        raise RuntimeError(str(e))


def calendar(athlete, first, last):
    try:
        return do.calendar(Intervals(*credentials(athlete)), first, last)
    except SystemExit as e:
        raise RuntimeError(str(e))


class Kept(Frozen):
    """A view of one athlete, and what it was made from."""
    data: Any
    mark: tuple
    at: float


_cache = {}


def stamp(athlete):
    """Changes when the athlete's stored data or their date does."""
    now = state.current(athlete)
    return now, athlete_today(athlete_config(now.settings))


def view(athlete, max_age=300):
    now, mark = time.monotonic(), stamp(athlete)
    kept = _cache.get(athlete)
    if not kept or kept.mark != mark or now - kept.at > max_age:
        kept = _cache[athlete] = Kept(data=read(athlete, do.view), mark=mark, at=now)
        study_soon(athlete, kept.data)
    return kept.data


# ---------- heart rate at an easy effort ----------

_studied = {}


def study_soon(athlete, v):
    """Work out the easy minutes of new activities in the background. Each needs its own download, so the page does not wait."""
    mark = v.today, v.dash.zones_of, tuple(sorted(str(a.id) for a in [*v.unplanned, *(c.done for c in v.sessions if c.done)]))
    if _studied.get(athlete) != mark:
        _studied[athlete] = mark
        threading.Thread(target=study, args=(athlete,), daemon=True).start()


def study(athlete, most=150):
    """Newest first. Activities that came through Strava cannot be read, which Intervals.icu decides."""
    try:
        who, now = Intervals(*credentials(athlete)), state.current(athlete)
        today = athlete_today(athlete_config(now.settings))
        sport_of = {t: s for s, types in progress.SPORTS.items() for t in types}
        new = [a for a in reversed(sorted(who.activities(today - timedelta(progress.SHOWN), today), key=lambda a: a.start_date_local))
               if a.type in sport_of and a.average_heartrate and str(a.id) not in now.efforts][:most]
        if not new:
            return
        settings = who.sport_settings()
        limit = {s: next((getattr(x, f) for x in settings if s in x.types), None) for s, f in (("Run", "threshold_pace"), ("Ride", "ftp"))}
        rows = health.fill(who.wellness(today - timedelta(progress.SHOWN), today), now.health)
        resting = {r.id: r.restingHR for r in rows if r.restingHR}
        found = {}
        for a in new:
            day, sport = progress.date.fromisoformat(a.start_date_local[:10]), sport_of[a.type]
            near = [v for n in range(-7, 8) if (v := resting.get(day + timedelta(n)))] or list(resting.values())
            if not near:
                continue                        # without a resting heart rate sessions cannot be compared
            hills = min(1.3, max(0.8, a.gap / a.average_speed)) if sport == "Run" and a.gap and a.average_speed else 1
            if not limit[sport]:
                continue
            try:
                got = progress.steady(who.streams(a.id), sport, limit[sport], hills)
            except RuntimeError as e:
                if "HTTP 4" not in str(e):
                    raise
                got = None                      # this one has no recording to read
            found[str(a.id)] = Steady(day=day, sport=sport, rest=round(sum(near) / len(near), 1), **(got or {}))
        if not found:
            return
        with locked(athlete):
            s = state.load(athlete)
            old = str(today - timedelta(400))
            s.efforts = {k: v for k, v in s.efforts.items() if str(v.day) > old} | found
            state.save(athlete, s)
    except (Exception, SystemExit) as e:
        _studied.pop(athlete, None)             # try again with the next look at Intervals.icu
        print(f"{athlete}: easy minutes not read ({type(e).__name__}: {e})")


# ---------- after a sync ----------

SETTLE = 20                                     # seconds of quiet: the phone sends its data in several parts
_waiting = {}


def check_soon(athlete):
    """Look at the plan once the phone is done sending."""
    if old := _waiting.pop(athlete, None):
        old.cancel()
    _waiting[athlete] = t = threading.Timer(SETTLE, check_now, (athlete,))
    t.daemon = True
    t.start()


def check_now(athlete):
    try:
        perform(athlete, do.check_plan)
    except do.Refused:
        pass                                    # no plan yet
    except Exception as e:
        with locked(athlete):
            s = state.load(athlete)
            do.note_check(s, athlete_config(s.settings), f"Could not check the plan: {e}")
            state.save(athlete, s)


# ---------- credentials ----------

def ensure_secrets(path=ROOT / ".env"):
    """Create the cookie secret once. Says whether it did."""
    if read_env(path).wp_session_secret:
        return False
    text = path.read_text() if path.exists() else ""
    path.touch(mode=0o600)
    path.chmod(0o600)
    path.write_text(text.rstrip("\n") + f"\nWP_SESSION_SECRET={secrets.token_urlsafe(32)}\n")
    return True


def same(a, b):
    return bool(b) and hmac.compare_digest(a.encode(), b.encode())


def badge(athlete):
    """What a signed-in cookie carries. Signing in with a new API key signs that athlete's other devices out."""
    who = login(athlete)
    return sha256(f"{athlete}:{who.api_key}".encode()).hexdigest() if who.secret else ""


def basic(header):
    """The athlete whose ID and API key are in an Authorization header, or None."""
    try:
        athlete, _, key = base64.b64decode(header.removeprefix("Basic "), validate=True).decode().partition(":")
    except ValueError:
        return None
    return athlete if same(key, login(athlete).api_key) else None


def me(request: Request, _=Depends(HTTPBasic())):
    return request.scope["athlete"]


Me = Annotated[str, Depends(me)]


class Attempts:
    """Wrong sign-ins per sender. After too many, that sender has to wait. Remembers a limited number of senders, the latest last."""

    def __init__(self, most=10, minutes=15, senders=5000):
        self.most, self.window, self.senders, self.wrong = most, minutes * 60, senders, {}

    @staticmethod
    def sender(address):
        """One line has a whole IPv6 network to itself, so that counts as one."""
        try:
            ip = ip_address(address.partition("%")[0])
        except ValueError:
            return address
        ip = getattr(ip, "ipv4_mapped", None) or ip
        return str(ip if ip.version == 4 else ip_network((ip, 64), strict=False))

    def recent(self, address):
        return [t for t in self.wrong.get(self.sender(address), ()) if time.monotonic() - t < self.window]

    def blocked(self, address):
        return len(self.recent(address)) >= self.most

    def failed(self, address):
        """Count it, and say so in the log the first time and when the sender is locked out."""
        times = [*self.recent(address), now := time.monotonic()][-self.most:]
        who = self.sender(address)
        self.wrong.pop(who, None)
        while self.wrong and (len(self.wrong) >= self.senders or now - next(iter(self.wrong.values()))[-1] >= self.window):
            del self.wrong[next(iter(self.wrong))]
        self.wrong[who] = times
        if len(times) in (1, self.most):
            print(f"wrong key or sign-in from {who!r}" + (", locked out" if len(times) == self.most else ""), flush=True)


def address(scope):
    return (scope.get("client") or ("unknown",))[0]


WAIT = "Too many wrong sign-ins. Try again in 15 minutes."


# No other site may show these pages in a frame, guess at file types, or learn which page a link was on.
HEADERS = [(b"x-frame-options", b"DENY"), (b"content-security-policy", b"frame-ancestors 'none'"),
           (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"same-origin")]


class Gate:
    """Pages need the sign-in cookie, /api the athlete ID and API key, /apple-health the phone's own key. Covers websockets too."""

    OPEN = ("/login", "/oauth/start", "/oauth/callback", "/healthz", "/privacy", "/favicon.ico")

    def __init__(self, app, env, attempts):
        self.app, self.env, self.attempts = app, env, attempts

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        plain = send

        async def send(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", ()), *HEADERS]}
            await plain(message)
        path = scope["path"]
        if path == "/apple-health":
            if self.attempts.blocked(address(scope)):
                return await PlainTextResponse(WAIT, 429)(scope, receive, send)
            scope["athlete"] = ok = health.whose(dict(scope["headers"]).get(b"authorization", b"").decode("latin-1"))
            if not ok:
                self.attempts.failed(address(scope))
            ok = ok and self.env.welcomes(ok)
            refuse = PlainTextResponse("The planner does not know this key. Make a new one under Settings.", 401)
        elif path.startswith("/api/"):
            auth = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
            if self.attempts.blocked(address(scope)):
                return await JSONResponse({"detail": WAIT}, 429)(scope, receive, send)
            scope["athlete"] = ok = basic(auth)
            if auth and not ok:
                self.attempts.failed(address(scope))
            ok = ok and self.env.welcomes(ok)
            refuse = JSONResponse({"detail": "Missing or wrong athlete ID and API key. Sign in on the web page once first."}, 401)
        else:
            session = scope.get("session", {})
            ok = path in self.OPEN or (same(session.get("auth", ""), badge(session.get("athlete")))
                                         and self.env.welcomes(session["athlete"]))
            refuse = RedirectResponse("/login", 303)
        if ok:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        await refuse(scope, receive, send)


HEAD = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Workout planner</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>
:root{color-scheme:light dark}body{font:16px system-ui;display:grid;place-items:center;min-height:90vh;margin:0}
form,main{display:grid;gap:12px;width:min(320px,86vw)}h1{font-size:22px;margin:0}
form{width:auto}input,button,a{font:inherit;padding:12px;border-radius:8px;border:1px solid #8888}
button,a{background:#1f6f5c;color:#fff;border:0;text-align:center;text-decoration:none}p{color:#c33;margin:0}</style></head><body>"""
LOGIN = HEAD + """<main><form method="post" action="/login"><h1>Workout planner</h1>
<label for="username">Intervals.icu athlete ID</label>
<input id="username" name="username" placeholder="i123456" autocomplete="username" autocapitalize="none" spellcheck="false" autofocus required>
<label for="password">API key</label>
<input id="password" name="password" type="password" autocomplete="current-password" required>
%s<button>Sign in</button>
<small>Both are in Intervals.icu under Settings, Developer Settings.</small></form>%o</main></body></html>"""
INTERVALS = """<a href="/oauth/start">Sign in with Intervals.icu</a>
<small>If you use Strava to sign in there, choose Connect with Strava on the next page.</small>"""

PRIVACY = HEAD.replace("place-items:center", "justify-items:center").replace("<title>", "<title>Privacy - ") + """<main style="width:min(640px,86vw);line-height:1.5;padding:24px 0">
<h1>Workout planner: privacy</h1>
<div>This is a personal planner on a computer at home, for the people of that home network. Each of them signs in with their own Intervals.icu account and sees only their own data. Whoever runs the computer can technically read what is stored on it.</div>
<div><b>What it reads from Intervals.icu:</b> activities, wellness, calendar and sport settings, to plan training.
<b>What it writes:</b> planned workouts on the calendar.</div>
<div><b>What it keeps:</b> the plan, gym and sport logs, any illness dates entered, the Apple Health data your iPhone sends if you set that up (daily sleep, heart, body and activity figures, a rough position, and the network address of the last 20 times it sent), and the key or token for Intervals.icu.
Copies of data read from Intervals.icu may be kept there too. All of it stays on that computer until its owner deletes it.</div>
<div><b>What it sends elsewhere:</b> the training location, or what you type in the city field, to Open-Meteo for the weather forecast, and the names and versions of the software it runs on to osv.dev to hear of security problems. Nothing is sold, used for advertising or shared with anyone else.</div>
<div><b>Cookies:</b> one, to stay signed in.</div>
<div><b>To stop access:</b> remove the app or its key in the Intervals.icu settings. Deleting the planner's data folder removes what it kept.</div>
<div><b>Contact:</b> the Intervals.icu account that registered this app.</div></main></body></html>"""


# ---------- API ----------

class Choice(Frozen):
    day: str = Field(examples=["today", "sat", "2027-01-05"])
    choice: str = Field(examples=["easy-ride"])
    minutes: int | None = None
    miles: float | None = None
    indoor: bool | None = None


class Swap(Choice):
    slot: str | None = None


class Skip(Frozen):
    day: str
    slot: str | None = None


class Test(Skip):
    on: bool = True


class Move(Skip):
    to: str
    force: bool = False


class Switch(Frozen):
    one: str
    two: str
    force: bool = False


class Sport(Frozen):
    sport: str
    minutes: int
    rpe: int
    day: str = "today"
    tracked: bool = False


class Gym(Frozen):
    day: str = "today"
    session: GymDay | None = None
    exercises: dict[str, Entry]


class Sick(Frozen):
    start: str = "today"
    until: str | None = None
    fever: bool = False
    note: str = ""


class Feeling(Frozen):
    how: Feel
    evening: bool = False


class Day(Frozen):
    day: str


class Place(Frozen):
    place: str


class Away(Frozen):
    form: TripForm
    replace: Date | None = None                 # the first day of the trip this changes
    reset: bool = False                         # also re-plan what was moved by hand in those weeks


def add_api(app):
    api = lambda method, path: getattr(app, method)("/api" + path)
    act = lambda who, action, body: perform(who, action, **body.model_dump())

    @app.exception_handler(do.Refused)
    async def refused(request, e):
        return JSONResponse({"detail": str(e), "can_force": e.can_force}, 409)

    @app.exception_handler(RuntimeError)
    async def failed(request, e):
        return JSONResponse({"detail": str(e)}, 502)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @api("get", "/view")
    def get_view(who: Me):
        return view(who, 30)

    @api("get", "/calendar")
    def get_calendar(first: str, last: str, who: Me):
        return calendar(who, first, last)

    @api("get", "/weeks")
    def get_weeks(who: Me):
        return read(who, do.weeks)

    @api("post", "/swap")
    def swap(b: Swap, who: Me):
        return act(who, do.swap, b)

    @api("post", "/add")
    def add(b: Choice, who: Me):
        return act(who, do.add, b)

    @api("post", "/fatigue-test")
    def fatigue_test(b: Test, who: Me):
        return act(who, do.fatigue_test, b)

    @api("post", "/skip")
    def skip(b: Skip, who: Me):
        return act(who, do.skip, b)

    @api("post", "/move")
    def move(b: Move, who: Me):
        return act(who, do.move, b)

    @api("post", "/switch")
    def switch(b: Switch, who: Me):
        return act(who, do.switch, b)

    @api("post", "/feel")
    def feel(b: Feeling, who: Me):
        return act(who, do.feel, b)

    @api("post", "/rest-day")
    def rest_day(b: Day, who: Me):
        return act(who, do.rest_day, b)

    @api("post", "/train-anyway")
    def train_anyway(b: Day, who: Me):
        return act(who, do.train_anyway, b)

    @api("post", "/trip/preview")
    def preview_trip(b: Away, who: Me):
        return read(who, do.preview_trip, b.form, b.replace, b.reset)

    @api("post", "/trip")
    def save_trip(b: Away, who: Me):
        return perform(who, do.save_trip, b.form, b.replace, b.reset)

    @api("post", "/trip/cancel")
    def cancel_trip(b: Day, who: Me):
        return perform(who, do.cancel_trip, b.day)

    @api("post", "/adjusted")
    def adjusted(who: Me):
        return perform(who, do.adjusted)

    @api("post", "/check")
    def check(who: Me):
        return act(who, do.check_plan)

    @api("post", "/as-planned")
    def as_planned(b: Day, who: Me):
        return act(who, do.as_planned, b)

    @api("post", "/refresh")
    def refresh(who: Me):
        return perform(who, do.refresh)

    @api("post", "/next")
    def next_week(who: Me):
        return perform(who, do.next_week)

    @api("post", "/start-over")
    def start_over(who: Me):
        return perform(who, do.start_over)

    @api("post", "/upload")
    def upload(who: Me):
        return perform(who, do.upload)

    @api("post", "/log")
    def log(b: Sport, who: Me):
        return act(who, do.log, b)

    @api("delete", "/log/{index}")
    def delete_log(index: int, who: Me):
        return perform(who, do.delete_log, index)

    @api("get", "/gym/{day}/{session}")
    def gym_form(day: str, session: GymDay, who: Me, extra: Annotated[list[str], Query()] = []):
        return read(who, do.gym_form, day, session, extra)

    @api("post", "/gym")
    def gym(b: Gym, who: Me):
        return perform(who, do.gym, b.day, b.exercises, b.session)

    @api("delete", "/gym/{day}/{exercise}")
    def delete_lift(day: str, exercise: str, who: Me):
        return perform(who, do.delete_lift, day, exercise)

    @api("delete", "/day-log/{day}")
    def unlog(day: str, who: Me):
        return perform(who, do.unlog, day)

    @api("post", "/sick")
    def sick(b: Sick, who: Me):
        return act(who, do.sick, b)

    @api("post", "/well")
    def well(who: Me, last: str = "today"):
        return perform(who, do.well, last)

    @api("delete", "/sick/{index}")
    def delete_sick(index: int, who: Me):
        return perform(who, do.delete_sick, index)

    @api("post", "/settings")
    def settings(b: SignUp, who: Me):
        return perform(who, do.settings, b)

    @api("post", "/location")
    def location(b: Place, who: Me):
        return act(who, do.location, b)


def screen(page, problem="", status=200):
    return HTMLResponse(page.replace("%s", f"<p role='alert'>{html.escape(problem)}</p>" if problem else ""), status)


def add_health(app, most=2_000_000):
    @app.post("/apple-health", include_in_schema=False)
    async def apple_health(request: Request):
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > most:
                return PlainTextResponse("Not saved. That is too much at once; ask for fewer days.", 413)
        text = body.decode("utf-8", "replace")
        if text.lstrip().startswith("{"):
            try:
                text = json.loads(text)["data"]
            except (ValueError, KeyError):
                text = None
            if not isinstance(text, str):
                return PlainTextResponse("Not saved. The request needs one text field called data.", 422)
        message, saved = await run_in_threadpool(health.receive, request.scope["athlete"], text, address(request.scope))
        if saved:
            check_soon(request.scope["athlete"])
        return PlainTextResponse(message, 200 if saved else 422)


def add_shortcut(app):
    @app.get("/planner-health.shortcut", include_in_schema=False)
    def planner_health(request: Request):
        web, origin = load_config().web, str(request.base_url)
        return Response(shortcut.file(health.address(web, origin)), media_type="application/octet-stream",
                        headers={"content-disposition": 'attachment; filename="planner-health-unsigned.shortcut"'})


def add_login(app, env, attempts):
    oauth = with_intervals(env)
    form = LOGIN.replace("%o", INTERVALS if oauth else "")

    def enter(request, athlete):
        _cache.pop(athlete, None)
        request.session.update(athlete=athlete, auth=badge(athlete))
        return RedirectResponse("/", 303)

    @app.get("/login", include_in_schema=False)
    def login_form():
        return screen(form)

    @app.post("/login", include_in_schema=False)
    async def sign_in(request: Request):
        if attempts.blocked(address(request.scope)):
            return screen(form, WAIT, 429)
        body = b""
        async for part in request.stream():          # never keep more than a sign-in can need
            body += part
            if len(body) > 2000:
                return screen(form, "That is too long for a sign-in.", 413)
        given = parse_qs(body.decode("utf-8", "replace"))
        try:
            athlete = await run_in_threadpool(signin.with_key, env, *(given.get(k, [""])[0] for k in ("username", "password")))
        except signin.Denied as e:
            attempts.failed(address(request.scope))
            await asyncio.sleep(1)                       # slows guessing
            return screen(form, str(e), 401)
        return enter(request, athlete)

    if not oauth:
        return

    @app.get("/oauth/start", include_in_schema=False)
    def start(request: Request):
        url, keep = signin.begin(env, f"{request.url.scheme}://{request.url.netloc}/oauth/callback")
        request.session["oauth"] = keep.model_dump()
        return RedirectResponse(url, 303)

    @app.get("/oauth/callback", include_in_schema=False)
    def callback(request: Request):
        try:
            keep = request.session.pop("oauth", None)
            athlete = signin.complete(env, keep and SignInAttempt(**keep), request.query_params)
        except signin.Denied as e:
            return screen(form, str(e), 401)
        return enter(request, athlete)


def create(env, secure=False):
    from nicegui import ui
    from . import page

    app = FastAPI(title="Workout planner", description="Every route under /api needs HTTP Basic sign-in: athlete ID and Intervals.icu API key."
                  " Sign in on the web page once first.")
    add_api(app)
    add_health(app)
    add_shortcut(app)

    attempts = app.state.attempts = Attempts()
    add_login(app, env, attempts)

    @app.get("/privacy", include_in_schema=False)
    def privacy():
        return HTMLResponse(PRIVACY)

    @app.get("/logout", include_in_schema=False)
    def logout(request: Request):
        request.session.pop("auth", None)
        request.session.pop("athlete", None)
        return RedirectResponse("/login", 303)

    page.register()
    app.add_middleware(Gate, env=env, attempts=attempts)
    app.add_middleware(SessionMiddleware, secret_key=env.wp_session_secret, max_age=90 * 86400, same_site="lax", https_only=secure)   # runs before Gate; lax, so the way back from Intervals.icu keeps the cookie
    ui.run_with(app, title="Workout planner", dark=None, favicon="🏃", reconnect_timeout=60, show_welcome_message=False)
    return app


def main(argv=None):
    p = argparse.ArgumentParser(prog="wp-web")
    p.add_argument("--init", action="store_true", help="create the cookie secret in .env, then stop")
    p.add_argument("--port", type=int)
    a = p.parse_args(argv)
    if a.init:
        return print("created the cookie secret" if ensure_secrets() else "the cookie secret is already there")
    env, cfg = read_env(), load_config().web
    if not env.wp_session_secret:
        raise SystemExit("Missing WP_SESSION_SECRET in .env. Run: wp-web --init")
    if cfg.public and not env.wp_athletes.strip():
        raise SystemExit("The planner has a public name, so say who may sign in: WP_ATHLETES=i123456 in .env.")
    advisories.keep_watch()
    host, port, domain = cfg.host, a.port or cfg.port, cfg.domain
    cert, key = tls.files(domain)
    if not cert.exists():
        return uvicorn.run(create(env), host=host, port=port, log_level="info", access_log=False)
    config = uvicorn.Config(create(env, secure=True), host=host, port=cfg.https_port, log_level="info", access_log=False,
                            ssl_certfile=cert, ssl_keyfile=key)
    config.load()
    tls.keep_fresh(domain, config.ssl)
    tls.redirect(host, port, f"https://{domain}:{cfg.https_port}/")
    uvicorn.Server(config).run()


if __name__ == "__main__":
    main()
