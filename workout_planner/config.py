import os
import re
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .models import Config, Env, Login

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("WP_DATA", ROOT / "data"))
ATHLETES = DATA / "athletes.parquet"
LOGINS = DATA / "logins"           # who signed in on the web page, and with what; one file each


def _over(base, own):
    return {**base, **{k: _over(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v for k, v in own.items()}}


def load_config(path=ROOT / "config.toml"):
    """config.toml, with config.local.toml beside it on top if there is one."""
    values, local = tomllib.loads(Path(path).read_text()), Path(path).with_name("config.local.toml")
    return Config(**(_over(values, tomllib.loads(local.read_text())) if local.exists() else values))


def athlete_config(settings):
    """config.toml with one athlete's own settings on top."""
    cfg = load_config()
    own = lambda part, *names: part.model_copy(update={k: v for k in names if (v := getattr(settings, k)) is not None})
    return own(cfg, "days").model_copy(update={
        "athlete": own(cfg.athlete, "timezone"), "plan": own(cfg.plan, "start_weekly_hours", "max_weekly_hours", "publish_from"),
        "gym": cfg.gym if settings.gym is None else tuple(settings.gym), "avoid": tuple(settings.avoid)})


def read_env(path=ROOT / ".env", over=()):
    """.env, with the values of `over` (such as os.environ) winning."""
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip()
    return Env(**{k.lower(): v for k, v in {**env, **dict(over)}.items()})


def login_path(athlete):
    if not re.fullmatch(r"i?\d{1,15}", athlete or ""):
        raise ValueError("Not an athlete ID")
    return LOGINS / f"{athlete}.json"


def login(athlete):
    """What the web sign-in stored for this athlete, or an empty Login."""
    try:
        return Login.model_validate_json(login_path(athlete).read_text())
    except (ValueError, FileNotFoundError):
        return Login()


def credentials(athlete):
    """(athlete id, secret, is it an OAuth token?). Without a web sign-in, the INTERVALS_ lines from .env."""
    who = login(athlete)
    if not who.secret:
        env = read_env(over=os.environ)
        who = Login(api_key=env.intervals_api_key if env.intervals_athlete_id == athlete else None)
    if not who.secret:
        raise SystemExit(f"{athlete} is not connected to Intervals.icu. Sign in on the web page first.")
    return athlete, who.secret, bool(who.access_token)


def default_athlete():
    """Whom ./wp works for when it is not told."""
    known = sorted(p.stem for p in LOGINS.glob("*.json"))
    if athlete := read_env(over=os.environ).intervals_athlete_id or (known[0] if len(known) == 1 else None):
        return athlete
    raise SystemExit("Say which athlete with --athlete: " + ", ".join(known) if known else
                     "Nobody has signed in yet. Do that on the web page, or put INTERVALS_ATHLETE_ID and INTERVALS_API_KEY in .env.")


def athlete_today(cfg):
    return datetime.now(ZoneInfo(cfg.athlete.timezone)).date()
