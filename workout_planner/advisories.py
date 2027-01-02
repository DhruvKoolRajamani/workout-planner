"""Once a day, asks the open OSV database whether an installed Python package has a known security problem. Only names and versions are sent."""
import threading
import time
from datetime import datetime
from importlib.metadata import distributions

import requests

URL = "https://api.osv.dev/v1/querybatch"
found = {}                                       # what the last check said: when, count, bad


def check():
    installed = sorted({(d.metadata["Name"], d.version) for d in distributions() if d.metadata["Name"]})
    r = requests.post(URL, timeout=60, json={"queries": [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v} for n, v in installed]})
    r.raise_for_status()
    answers = r.json()["results"]
    if len(answers) != len(installed):
        raise ValueError("an incomplete answer")
    bad = [f"{n} {v}" for (n, v), a in zip(installed, answers) if a.get("vulns")]
    found.update(when=f"{datetime.now():%Y-%m-%d}", count=len(installed), bad=bad)
    return bad


def summary():
    if not found:
        return "", False
    bad = found["bad"]
    what = f"known security problems in {', '.join(bad)}. Update and install again." if bad else "no known security problems."
    return f"Software check of {found['when']}, {found['count']} packages: {what}", bool(bad)


def keep_watch():
    def loop():
        while True:
            try:
                if bad := check():
                    print("known security problems in:", ", ".join(bad), flush=True)
            except Exception as e:                   # try again at the next check
                print(f"software check failed: {type(e).__name__}", flush=True)
            time.sleep(24 * 3600)
    threading.Thread(target=loop, daemon=True).start()
