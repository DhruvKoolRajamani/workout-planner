import time

import requests

from .models import Curve, Event, LoadSummary, Profile, RawActivity, SportSettings, Wellness

BASE = "https://intervals.icu/api/v1"


class Intervals:
    def __init__(self, athlete_id, secret, bearer=False):
        self.path = f"/athlete/{athlete_id}"
        self.http = requests.Session()
        if bearer:
            self.http.headers["Authorization"] = f"Bearer {secret}"
            self.http.trust_env = False          # a ~/.netrc entry must not replace the header
        else:
            self.http.auth = ("API_KEY", secret)
        self.http.headers["User-Agent"] = "Mozilla/5.0 workout-planner/0.1"

    def _call(self, method, path, whole=False, **kw):
        for attempt in range(4):
            r = self.http.request(method, BASE + ("" if whole else self.path) + path, timeout=60, **kw)
            # A 5xx on POST may have been applied, so only 429 is retried for writes.
            if r.status_code == 429 or (method == "GET" and r.status_code >= 500):
                if attempt < 3:
                    time.sleep(float(r.headers.get("Retry-After") or 2**attempt))
                    continue
            if r.status_code == 401:
                raise RuntimeError("Intervals.icu no longer accepts the stored sign-in. Sign out of the web page and in again.")
            if not r.ok:
                raise RuntimeError(f"{method} {path}: HTTP {r.status_code} {r.text[:300]}")
            return r.json() if r.content else None

    def _many(self, model, path, **params):
        return [model(**x) for x in self._call("GET", path, params={k: str(v) for k, v in params.items()})]

    def profile(self):
        return Profile(**self._call("GET", ""))

    def events(self, oldest, newest):
        return self._many(Event, "/events", oldest=oldest, newest=newest)

    def activities(self, oldest, newest):
        return self._many(RawActivity, "/activities", oldest=oldest, newest=f"{newest}T23:59:59")

    def wellness(self, oldest, newest):
        return self._many(Wellness, "/wellness", oldest=oldest, newest=newest)

    def summary(self, start, end):
        return self._many(LoadSummary, "/athlete-summary", start=start, end=end)

    def pace_curves(self, windows):
        """Best running efforts of each (first, last) period, Strava runs included."""
        found = self._call("GET", "/pace-curves", params={"type": "Run", "curves": ",".join(f"r.{a}.{b}" for a, b in windows)})
        return [Curve(**c) for c in (found or {}).get("list") or []]

    def streams(self, activity):
        """{kind: values} second by second, for one activity."""
        r = self._call("GET", f"/activity/{activity}/streams", whole=True, params={"types": "time,heartrate,velocity_smooth,watts"})
        return {s["type"]: s.get("data") or [] for s in r or []}

    def sport_settings(self):
        return self._many(SportSettings, "/sport-settings")

    def create_event(self, body):
        return Event(**self._call("POST", "/events", params={"upsertOnUid": "false"}, json=body.model_dump()))

    def update_event(self, event_id, body):
        return Event(**self._call("PUT", f"/events/{event_id}", json=body.model_dump()))

    def delete_event(self, event_id):
        return self._call("DELETE", f"/events/{event_id}")
