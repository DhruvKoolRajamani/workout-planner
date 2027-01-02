from asyncio import sleep as real_sleep
from datetime import date
from types import SimpleNamespace

import pytest

pytest.importorskip("nicegui")
from fastapi.testclient import TestClient

from workout_planner import actions as do
from workout_planner import config, service, signin
from workout_planner import state as st
from workout_planner.models import Env, Event, RawActivity, SportSettings, Wellness

ENV = Env(wp_session_secret="s" * 32)


@pytest.fixture(scope="module")
def client():
    return TestClient(service.create(ENV), follow_redirects=False)


KEYS = {"key-1": "i1", "key-1b": "i1", "key-2": "i2"}
ME = {"username": " I1 ", "password": "key-1"}
OTHER = {"username": "i2", "password": "key-2"}


@pytest.fixture(autouse=True)
def fresh(client, monkeypatch, tmp_path):
    """No athletes yet, and a stand-in for Intervals.icu that knows three keys of two people."""
    client.cookies.clear()
    client.app.state.attempts.wrong.clear()
    monkeypatch.setattr(config, "LOGINS", tmp_path / "logins")
    monkeypatch.setattr(st, "DATA", tmp_path)
    monkeypatch.setattr(st, "ATHLETES", tmp_path / "athletes.parquet")
    st._seen.clear()
    service._cache.clear()
    monkeypatch.setattr(service.asyncio, "sleep", lambda s: real_sleep(0))

    def whoami(url, auth, timeout):
        assert url.endswith("/athlete/0")
        who = KEYS.get(auth[1].decode())
        return SimpleNamespace(ok=bool(who), status_code=200 if who else 401, json=lambda: {"id": who, "timezone": "Europe/Paris"})
    monkeypatch.setattr(signin.requests, "get", whoami)


def test_pages_need_the_athletes_own_key(client):
    assert client.get("/healthz").status_code == 200
    for path in ("/", "/docs", "/openapi.json", "/_nicegui/x"):
        assert client.get(path).headers["location"] == "/login"
    assert "/oauth/start" not in client.get("/login").text
    for who, key in (("i1", "wrong"), ("i1", "\u00e9"), ("i1", ""), ("", "key-1"), ("i1", "key-2"), ("i2", "key-1"), ("../i1", "key-1")):
        assert client.post("/login", data={"username": who, "password": key}).status_code == 401
    assert client.get("/docs").status_code == 303 and st.athletes() == [] and not config.LOGINS.exists()
    assert client.post("/login", data=ME).headers["location"] == "/"
    assert client.get("/docs").status_code == 200
    client.get("/logout")
    assert client.get("/docs").status_code == 303


def test_a_new_athlete_starts_empty_and_an_existing_one_is_kept(client):
    client.post("/login", data=ME)
    assert config.login_path("i1").stat().st_mode & 0o777 == 0o600 and config.credentials("i1") == ("i1", "key-1", False)
    first = st.load("i1")
    assert not first.approved and first.settings.timezone == "Europe/Paris"
    first.approved = True
    st.save("i1", first)
    client.post("/login", data=ME)
    assert st.load("i1").approved


def test_two_athletes_never_see_each_other(client, monkeypatch):
    seen = []
    monkeypatch.setattr(service, "study_soon", lambda *a: None)
    monkeypatch.setattr(service, "App", lambda athlete: seen.append(athlete) or athlete)
    monkeypatch.setattr(do, "view", lambda app: {"of": app})
    client.post("/login", data=ME)
    client.post("/login", data=OTHER)
    for who, key in (("i1", "key-1"), ("i2", "key-2"), ("i1", "key-1")):
        assert client.get("/api/view", auth=(who, key)).json() == {"of": who}
    assert seen == ["i1", "i2"]                      # and each has a cache of their own
    for who, key in (("i1", "key-2"), ("i2", "key-1"), ("i3", "key-1"), ("../i1", "key-1"), ("i1", "")):
        assert client.get("/api/view", auth=(who, key)).status_code == 401
    monkeypatch.setattr(do, "skip", lambda app, day, slot: do.Outcome(message=app))
    assert client.post("/api/skip", json={"day": "today"}, auth=("i2", "key-2")).json()["message"] == "i2"


def test_a_new_key_signs_only_that_athletes_devices_out(client):
    def signed_in(who):
        client.cookies.clear()
        client.post("/login", data=who)
        return client.cookies.get("session")

    def status(cookie):
        client.cookies.clear()
        client.cookies.set("session", cookie)
        return client.get("/docs").status_code
    mine, other = signed_in(ME), signed_in(OTHER)
    signed_in(ME)
    assert (status(mine), status(other)) == (200, 200)
    new = signed_in({"username": "i1", "password": "key-1b"})
    assert (status(mine), status(other), status(new)) == (303, 200, 200)


def test_privacy_page_is_open(client):
    r = client.get("/privacy")
    assert r.status_code == 200 and "Open-Meteo" in r.text


def test_api_needs_the_key_and_a_cookie_is_not_enough(client):
    client.post("/login", data=ME)
    assert client.post("/api/refresh").status_code == 401
    assert client.post("/api/refresh", headers={"Authorization": "Basic no"}).status_code == 401


def test_api_reports_refusals_and_failures(client, monkeypatch):
    auth, seen = ("i1", "key-1"), []
    client.post("/login", data=ME)

    def fake(who, action, *a, **k):
        seen.append((action, a, k))
        if action is do.move:
            raise do.Refused("too close", True)
        if action is do.refresh:
            raise RuntimeError("Intervals.icu is down")
        return do.Outcome(message="ok")
    monkeypatch.setattr(service, "perform", fake)
    r = client.post("/api/move", json={"day": "today", "to": "sat"}, auth=auth)
    assert (r.status_code, r.json()) == (409, {"detail": "too close", "can_force": True})
    assert client.post("/api/refresh", auth=auth).status_code == 502
    assert client.post("/api/gym", json={"exercises": {"bench": {"sets": [[130, 8]], "rpe": 8}}}, auth=auth).json()["message"] == "ok"
    assert seen[-1][1] == ("today", {"bench": do.entry([(130, 8)], 8)}, None)


def test_secrets_are_made_once_and_keep_the_key(tmp_path):
    env = tmp_path / ".env"
    env.write_text("INTERVALS_API_KEY=k")
    assert service.ensure_secrets(env) is True
    first = env.read_text()
    assert first.startswith("INTERVALS_API_KEY=k\n") and env.stat().st_mode & 0o777 == 0o600
    assert service.ensure_secrets(env) is False and env.read_text() == first


OAUTH = Env(intervals_client_id="7", intervals_client_secret="x", wp_session_secret="s" * 32)
ALL = "ACTIVITY:READ,WELLNESS:READ,CALENDAR:WRITE,SETTINGS:READ"


@pytest.mark.parametrize("athlete, scope, state, ok", [
    ("i1", ALL, None, True), ("i1", ALL.replace("ACTIVITY:READ", "ACTIVITY:WRITE"), None, True),
    ("i2", ALL, None, True), ("", ALL, None, False), ("i1", "ACTIVITY:READ", None, False), ("i1", ALL, "forged", False)])
def test_sign_in_through_intervals(monkeypatch, athlete, scope, state, ok):
    from urllib.parse import parse_qs, urlsplit
    sent = {}

    class Reply:
        ok, status_code = True, 200
        json = staticmethod(lambda: {"access_token": "T", "scope": scope, "athlete": {"id": athlete}})
    monkeypatch.setattr(signin.requests, "post", lambda url, data, timeout: sent.update(data) or Reply)
    monkeypatch.setattr(signin.Intervals, "_call", lambda *a, **k: {})
    monkeypatch.setattr("nicegui.ui.run_with", lambda *a, **k: None)          # NiceGUI starts only once per process
    c = TestClient(service.create(OAUTH), follow_redirects=False)
    assert "/oauth/start" in c.get("/login").text and "API key" in c.get("/login").text
    q = parse_qs(urlsplit(c.get("/oauth/start").headers["location"]).query)
    assert q["redirect_uri"] == ["http://testserver/oauth/callback"] and q["code_challenge_method"] == ["S256"]
    r = c.get("/oauth/callback", params={"code": "c", "state": state or q["state"][0]})
    assert (r.status_code == 303) is ok and (c.get("/docs").status_code == 200) is ok
    assert config.LOGINS.exists() is ok
    if ok:
        assert sent["code_verifier"] and config.login_path(athlete).stat().st_mode & 0o777 == 0o600
        assert config.credentials(athlete) == (athlete, "T", True) and st.athletes() == [athlete]
        assert c.get("/oauth/callback", params={"code": "c", "state": q["state"][0]}).status_code == 401      # used once


def test_calendar_shows_what_was_done():
    class Client:
        activities = staticmethod(lambda a, b: [RawActivity(**x) for x in ({"id": "i9", "start_date_local": "2026-12-30T16:32:11", "type": "Run", "name": "Easy run", "distance": 9088.44,
                                                 "moving_time": 3966, "icu_training_load": 72, "average_heartrate": 158, "paired_event_id": 5},
                                                {"id": "s1", "start_date_local": "2026-12-30T08:00:00", "source": "STRAVA"})])
        events = staticmethod(lambda a, b: [Event(**x) for x in ({"id": 5, "category": "WORKOUT", "name": "Easy run 5 mi", "start_date_local": "2026-12-30T00:00:00", "type": "Run"},
                                            {"id": 6, "category": "TARGET", "start_date_local": "2026-12-28T00:00:00"})])
    c = do.calendar(Client, "2026-12-30", "2026-12-30")
    assert [e.done for e in c.planned] == [True]
    assert [(a.miles, a.minutes, a.pace, a.load) for a in c.done] == [(0, 0, None, None), (5.65, 66, "11:42", 72)]
    with pytest.raises(do.Refused):
        do.calendar(Client, "2026-01-01", "2026-12-30")


def test_plain_http_only_redirects():
    import requests
    from workout_planner import tls
    server = tls.redirect("127.0.0.1", 0, "https://name:8443/")
    url = f"http://127.0.0.1:{server.server_port}"
    assert requests.request("GET", url + "/healthz").status_code == 200
    r = requests.request("GET", url + "/login?password=x", allow_redirects=False)
    assert (r.status_code, r.headers["Location"]) == (307, "https://name:8443/")
    server.shutdown()


def test_the_duckdns_token_never_reaches_an_error(monkeypatch):
    from workout_planner import tls

    def down(url, params, timeout):
        raise tls.requests.ConnectionError(f"{url}?token={params['token']}")
    monkeypatch.setattr(tls, "read_env", lambda: Env(duckdns_token="hush"))
    monkeypatch.setattr(tls.requests, "get", down)
    with pytest.raises(SystemExit) as e:
        tls.duckdns("name", "txt")
    assert "hush" not in str(e.value)


def test_only_invited_athletes_get_in(client, monkeypatch):
    client.post("/login", data=ME)
    client.post("/login", data=OTHER)
    monkeypatch.setattr("nicegui.ui.run_with", lambda *a, **k: None)
    c = TestClient(service.create(ENV.model_copy(update={"wp_athletes": "I1, i7"})), follow_redirects=False)
    r = c.post("/login", data=OTHER)
    assert r.status_code == 401 and "private" in r.text and c.get("/docs").status_code == 303
    assert c.get("/api/view", auth=("i2", "key-2")).status_code == 401              # signed in before the list existed
    assert c.post("/login", data=ME).status_code == 303 and c.get("/docs").status_code == 200
    c.cookies = client.cookies                                                      # the other athlete's older cookie
    assert c.get("/docs").status_code == 303


def test_guessing_is_stopped(monkeypatch):
    monkeypatch.setattr("nicegui.ui.run_with", lambda *a, **k: None)
    new = lambda: TestClient(service.create(ENV), follow_redirects=False)
    c = new()
    assert [c.post("/login", data={**ME, "password": "no"}).status_code for _ in range(11)] == [401] * 10 + [429]
    assert c.post("/login", data=ME).status_code == 429 and c.get("/api/view", auth=("i1", "key-1")).status_code == 429
    c = new()
    assert [c.get("/api/view", auth=("i1", "no")).status_code for _ in range(11)] == [401] * 10 + [429]
    assert new().post("/login", data={"username": "x" * 5000}).status_code == 413
    a = service.Attempts(most=1, minutes=0)
    a.failed("x")
    assert not a.blocked("x")


def test_no_other_site_may_frame_the_pages(client):
    for r in (client.get("/login"), client.get("/"), client.get("/api/view")):
        assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"


def test_own_values_win_over_the_shared_ones(tmp_path):
    shared = config.ROOT / "config.toml"
    (tmp_path / "config.toml").write_text(shared.read_text())
    plain = config.load_config(tmp_path / "config.toml")
    assert plain.web.domain == plain.web.public == ""
    (tmp_path / "config.local.toml").write_text('[web]\ndomain = "a.duckdns.org"\n')
    own = config.load_config(tmp_path / "config.toml")
    assert own.web.domain == "a.duckdns.org" and own.web.port == plain.web.port and own.days == plain.days


def test_easy_minutes_are_read_once_and_kept(client, monkeypatch):
    client.post("/login", data=ME)
    asked = []

    class Fake:
        def __init__(self, *a): pass
        def sport_settings(self): return [SportSettings(types=["Run"], threshold_pace=3.0)]
        def wellness(self, *a): return [Wellness(id=date.today(), restingHR=50)]
        def activities(self, *a):
            return [RawActivity(id=f"i{n}", type="Run", start_date_local=f"{date.today()}T0{n}:00:00", average_heartrate=150) for n in (1, 2)]

        def streams(self, activity):
            asked.append(activity)
            if activity == "i2":
                raise RuntimeError("GET /activity/i2/streams: HTTP 404")
            return {"time": list(range(3600)), "heartrate": [150] * 3600, "velocity_smooth": [2.4] * 3600}
    monkeypatch.setattr(service, "Intervals", Fake)
    service.study("i1")
    kept = st.load("i1").efforts
    assert kept["i1"].hr == 150 and kept["i1"].rest == 50 and kept["i2"].minutes == 0
    service.study("i1")
    assert sorted(asked) == ["i1", "i2"]
