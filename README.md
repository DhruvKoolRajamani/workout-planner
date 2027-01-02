# Workout planner

Turns an [Intervals.icu](https://intervals.icu) annual plan into dated, structured runs, rides and gym sessions, and re-plans them from what you actually do,
how you slept and how you feel. It runs on your own machine as a web app for laptop and phone, and several athletes can use it, each with their own plan.

It never changes your targets, phases, notes or races: it only touches events it created (`external_id` starting `wp:`).

![Today tab: recovery, strain and form rings, the check-in, today's training and the fitness trend](docs/today.png)

*Every picture here shows an invented athlete with made-up data.*

- [A tour of the app](#a-tour-of-the-app)
- [Setup](#setup) and [adding an athlete](#another-athlete)
- [Rules](#rules) and [races](#races): how it decides
- [Apple Health](#apple-health)
- [Terminal](#terminal): the same from the command line
- [Running the server](#running-the-server), [data](#data) and [data limits](#data-limits)

## A tour of the app

### Today

The first page: how recovered you are, what to do about it, and the trends behind it.

<img src="docs/today-phone.png" width="300" alt="Today tab on a phone, with the Sync Health button above the three rings">

- **Recovery** (0 to 100): HRV against your 30-day average 50%, resting heart rate 30%, sleep against 8 hours 20%. An ordinary day scores 60 on the first two. What has no data leaves its weight to the rest, and each average needs 7 days.
  It is a morning score and hardly moves during the day.
- **Strain**: today's load against today's plan, gym counted by effort.
- **Form**: fitness minus fatigue, in the zones Intervals.icu uses. Strain and form follow as your workouts reach Intervals.icu.
- **Four dials**: the load planned for today, this week against its target, fitness, and VO2 max as your watch estimates it.
- **How do you feel?** A check-in for the morning and, from 5 pm, one for the evening. Both steer the plan; see [Rules](#rules).
- **Today's training** also says what the last check after a sync did, and why. *Keep as planned* takes a harder session back.
- **Below that**: fitness, fatigue, form and HRV over 30 to 90 days with a forecast from the plan; resting heart rate, HRV, sleep and fitness ramp; load per day coloured by recovery; load per week
  against the target; time in heart rate zones; 14 nights of sleep; and the numbers as a table.
- **Progress**: see below.
- A warning shows when resting heart rate is more than 5 above average while form is below -25.

![Evening check-in: tired tonight after a fresh morning, and what that means](docs/evening.png)

*The evening check-in is read against the morning's. Here, one without training in between.*

![Progress section: race outlook, threshold pace, cycling eFTP, and heart rate at an easy pace and power](docs/progress.png)

*Progress over months, from invented data.*

- **Race outlook**: the next running race with a target time, if you raced it today. It takes your threshold pace and the share of it recreational runners hold: 97 to 101% for 10 km, 92 to 96% for a half and 81 to 89% for a marathon.
  The marathon range follows [Smyth 2020](https://pmc.ncbi.nlm.nih.gov/articles/PMC7664951), where the average was 85% with a wide spread; the other two are estimates.
- **Threshold pace**: the critical speed Intervals.icu fits to your best efforts of 90 days, every two weeks for a year. Runs from Strava count too.
- **Cycling eFTP**: what Intervals.icu keeps for each day.
- **Heart rate at an easy pace or power**: each session's easy minutes after a 10 minute warm-up, converted to one effort, so a slower day does not look like a fitter one. It needs 12 such minutes and a recording Intervals.icu may share, which
  leaves out activities from Strava. A trend shows after 6 sessions over 3 weeks, and only if it is clearer than the spread between sessions. Drift compares the two halves of sessions with 40 easy minutes.

### Plan

![Plan tab: one card per day with weather, sessions and buttons to change them](docs/plan.png)

Opens on today; scroll up for earlier days, back to the start of last week, and press *Today* to come back. A card per day with the weather and your form going in. *Change* swaps a session for another, moves or skips it; the bed clears a day and the plus adds something.
Finished workouts show what you did. Tuesday's run here was made harder after a good night. *Next week* generates the following week, *Refresh week* re-plans the rest of this one, and nothing reaches your
calendar before you press *Upload* the first time.

### Calendar

![Calendar tab: a day with its run and mobility session written out in steps](docs/calendar.png)

What Intervals.icu holds for a day or a month, with every step written out. From there it reaches your watch or bike computer.

### Gym

![Gym tab: a push session with weight, reps and effort per set](docs/gym.png)

Each exercise with its target, and boxes for what you did. What you log sets the next weights. Any exercise can be added, on any day, planned or not.

### Log, Season and Settings

![Season tab: how each race is treated, and the weekly target next to the planned load](docs/season.png)

- **Season**: how each race is treated, and your weekly targets next to what is planned.
- **Log**: unplanned sport by minutes and effort, illness, and what you logged before.
- **Settings**: your answers from the sign-up form, weather city, exercises to avoid, and Apple Health.

## Setup

    cp .env.example .env && chmod 600 .env             # keys and secrets
    cp config.local.example.toml config.local.toml     # your location and domain names; delete what you do not need
    python3 -m venv .venv && .venv/bin/python -m pip install -e '.[web]'      # for ./wp and the tests
    ./deploy/install.sh                                # the web app as a service under its own account

Needs Linux with systemd, Python 3.11 or newer and an Intervals.icu account. Sign in at `http://<its address>:8090`, fill in the form, look the plan over and press Upload. Nothing reaches the calendar before that.
`./wp` does the same from the terminal for the athlete in `.env`, or `./wp --athlete i123456 today` when several people have signed in.

## Another athlete

They open the web page and sign in with their own athlete ID and API key, then fill in the form: city for the weather, goal and race day, a normal
week now, hours, gym sessions, recent lifts, injuries, and which day is for what. All of it can be changed later on the Settings tab.

- Weekly load comes from Run and Ride targets in their Intervals.icu calendar. Without any, it grows 5% a week from their last four weeks (or from the form), with every fourth week easier.
- Hard sessions appear only above a weekly load of 110. Races in the calendar or the form get a taper and an easy week after.
- Runs need a threshold pace in their Intervals.icu settings.

## Rules

- **After each Health sync** the plan is checked and your calendar updated, about 20 seconds after the phone is done. Signs of fatigue ease the next hard session or make a rest day (below).
  If recovery is 67% or more and there is no sign of fatigue, an automatic rest day for today is taken back; otherwise today's run or ride goes up one notch: a repeat more, a little longer, or strides or
  tempo in an easy one. At most twice in 7 days (`max_step_ups`), only before you have trained, never next to a hard day if today is meant to be easy, in an easy or taper week, within 10 days of a race, in the
  two weeks after illness, or beyond the growth limit. The weekly rest day and the days and sessions you picked stay. `./wp as-planned today` undoes it.
- **Otherwise load is only removed automatically.** Missed sessions are not made up; `refresh` tells you if one still fits.
- **Growth limit:** a week may exceed the 4-week average by 20% in total and 25% in running.
- **Illness:** full rest, then easy-only for as long as you were ill (2-10 days, plus 3 with fever).
- **Hard days:** at most two hard sessions a week besides the long run, never two hard runs in a row.
- **Rest:** one weekday a week holds nothing at all. Another day becomes a full rest day when two points add up: form at -20% of fitness (1) or
  -30% (2), feeling tired (1) or exhausted (2), an effort of 8/10 or more in the last two days (1), HRV or resting heart rate well off your usual (1
  each), or else a recovery score below 34% (1); feeling fresh takes one off. It is today, or tomorrow if you already trained or did the evening check-in. Its sessions trade places with the week's rest day if that is
  still ahead and they fit there, else they are left out. Days you picked yourself stay unless you feel exhausted. It is never automatic twice in a row.
- **Evening check-in** (from 5 pm; after midnight until 4 am it is for the day before): it replaces the morning's, and the change between them counts. One step down to tired after training is normal and counts
  for nothing. Without training it counts as tired, and from fresh to tired as two points, enough for a rest day tomorrow even after a day off. Feeling better cancels the morning. It holds until the next morning's check-in.
- **Your picks** (marked `*`) are not trimmed to fit the week; other sessions are.
- **Your calendar edits win:** events you change or delete in Intervals.icu are left alone.
- **Weather:** a run goes outdoors at 0-25 C when sunny, a ride at 16-35 C when dry, if the whole session fits in your usual window. Otherwise it is marked indoor. Decided up to 7 days ahead. Limits are in `config.toml` (your own values go in `config.local.toml`); while travelling use `./wp location "Miami"`.
- **Gym results** are written under "WHAT I DID" in that day's calendar event. Log whenever you like, any exercise: results join the gym session planned that day, else this week's unfinished one of the same kind moves to that day, else an extra one is added.
- **Gym exercises** take turns every four weeks; bench, deadlift, squat and calf raises stay. Legs start with jumps.
- **Gym weights:** main lifts are a share of estimated 1-rep max from your log, rising at most 5% per logged session. Complete every set at RPE 8 or less and the next weight goes up 5 lb. Other lifts go up once every set reaches the top of its rep range.

## Races

Put your races on the Intervals.icu calendar as A, B or C races, with a distance and, if you have one, a target time. The planner reads all of them
and never changes them or your weekly targets. The Season tab shows how it treats each one.

- **The season builds towards** the race with the highest priority, and of several the last one. It and every A race get a taper: at most 75%, 60%
  and 50% of the biggest recent week for a half or longer, over fewer weeks for shorter races.
- **B races** are stepping stones: an easier race week, nothing hard in the two days before, then 3 to 14 easy days depending on the distance.
- **C races** are trained through: one easy day before and half the recovery.
- **Key runs** follow the next running race: hills and VO2 max repeats first, then threshold in turn with VO2 max, then race pace. Easy weeks get
  10-second hill sprints and other weeks a few strides after an easy run. A target time sets the race pace,
  within what your threshold pace makes possible. Without one, the pace comes from your threshold.
- **Long runs** grow by at most a mile or 10% at a time, up to 18 miles or 3 h 15 min for a marathon.
- **Riding** moves gradually to running before a running race, less so while a cycling race is near. The combined load stays yours.

Where the rules come from: two weeks of taper with 41-60% less volume and unchanged intensity
([Bosquet 2007](https://pubmed.ncbi.nlm.nih.gov/17762369/), [Wang 2023](https://pubmed.ncbi.nlm.nih.gov/37163550/)), threshold work before race-specific and
hard work ([Filipas 2022](https://pubmed.ncbi.nlm.nih.gov/34792817/), in well-trained men), VO2 max repeats of 2 minutes or more, 15 minutes in total
([Wen 2019](https://pubmed.ncbi.nlm.nih.gov/30733142/), [Helgerud 2007](https://pubmed.ncbi.nlm.nih.gov/17414804/)), hill repeats
([Barnes 2013](https://pubmed.ncbi.nlm.nih.gov/23538293/), 20 well-trained runners), heavy lifting with jumps
([Llanos-Lagos 2024](https://link.springer.com/article/10.1007/s40279-023-01978-y)), and long runs and volume
([Fokkema 2020](https://pubmed.ncbi.nlm.nih.gov/32421886/), an association, not proof). The recovery days after a race are common coaching practice; no good study was found.

## Travel

**Travel** on the Plan page takes the first and last day away, whether you can run or use a gym there, and if you fly the longest flight and the time difference.
It shows what would change before anything is saved.

![Travel preview for a weekend away: what moves, what gets easier and what is left out](docs/travel.png)

- **Where training goes:** the long run comes first, then the hard run, the long or hard ride, and legs, pull and push. Each moves to the nearest free day of the same week,
  before the trip if possible. An easy session may make room. What finds no place is left out and never made up. Rides never stay on trip days, as the bike is at home.
- **On the trip:** without a run or gym ticked the days are empty. **Add a run** and **Add gym** are on each day, and anything recorded counts. On the travel days a run is easy and at most 45 minutes; gym is the light version.
- **After a flight of 3 hours or more** nothing is hard the next day. From 3 time zones on, nothing is hard for a day per zone going east and half a day per zone going west, at most 4 days.
- **Your own changes stay.** Sessions you moved are kept, unless you choose **Plan those again too**. Cancelling puts back what is still ahead.
- **Jet lag from the phone:** the dates in a Health sync carry the phone's time zone, so a move of 3 zones or more eases the days after it without entering a trip.
  With the location step (Settings, Apple Health, Notice travel and jet lag) a journey of 2000 km within a zone counts as one day. Only the latest position is kept, rounded to about 10 km.
  It needs the phone to reach the planner while away, so a `public` name (see Apple Health). With only a home address the journey is noticed when you are back.

The 3 hours, the 3 zones and the days per zone follow the [consensus statement on travel fatigue and jet lag in athletes](https://link.springer.com/article/10.1007/s40279-021-01502-0) (2021),
which calls its evidence mostly weak and advises low to moderate intensity on arrival. It gives no amount to cut: the 45 minutes, the 4 days and the 2000 km are this planner's own caution.

A session dragged to another day on the Intervals.icu calendar is taken over as your move.

## Apple Health

Intervals.icu gets no sleep or HRV from some watches, and only an iPhone can read its Health data. So a Shortcut on the phone sends it: each athlete makes a key
under Settings, Apple Health, and follows the steps there. No developer account or extra app is needed.

![Apple Health in Settings: the key, recent syncs with their network address, and the setup steps](docs/health.png)

- `workout_planner/shortcut.py` builds the finished Shortcut, offered as a download there. A Mac signs it once (`shortcuts sign`); it asks for the key when it is added,
  so the file holds no secret. It sends and opens nothing. An automation in Shortcuts can run it every morning; iOS cannot start one when a pinned web page opens.
- After adding it, check the **Type** of every Find Health Samples. Shortcuts turns a name it does not know into Steps, and the names it stores are not documented.
- The Shortcut posts one text to `/apple-health` with the key as a bearer token. The key can only add Health data; the planner stores a digest of it.
- The text has a heading per kind (`hrv`), then its start dates, then its values, one per line; `sleep` has end dates in between. `workout_planner/health.py` turns
  that into one row a day in the athlete's `health` column, in the same Parquet file as everything else.
- Sleep counts for the day you wake up. HRV counts only while asleep, if there is sleep data. Where Intervals.icu has HRV or resting heart rate itself, that wins.
- Steps, active energy and exercise need a filter on the watch as Source, or Shortcuts counts the watch and the iPhone both. The file cannot set it, as the name differs per person.
- With a `public` name the Shortcut sends there, so it works anywhere. It cannot pass a browser login, so exactly that one path skips it, in two places:
  an Access application for `<public>/apple-health` with a **Bypass** policy for everyone, and the first rule in `deploy/tunnel.example.yml`.
  What is open to the internet is then this one path: it takes a valid key and never returns stored data. A sender (one IPv4 address or one IPv6 /64) waits 15 minutes after 10 wrong keys.
- Whoever has the key can send false data, which changes the plan, so treat the key and copies of the Shortcut as secret. Settings lists the recent syncs and where they came from.
  Values older than a month can be filled in but not replaced. **New key** locks the old one out.
- Without a `public` name it works on the home network. Missed days arrive with the next run.

## Terminal

The web app and `./wp` do the same things to the same data.

### Every day

| Command | Effect |
|---|---|
| `./wp today` | Weather, today's plan, and everything you could do instead |
| `./wp swap today long-run --miles 9` | Do something else |
| `./wp swap tomorrow easy-ride --minutes 90 --indoor` | A trainer ride during meetings |
| `./wp swap today original` | Undo |
| `./wp fatigue-test sat` | Add the 3 min submaximal fatigue test to that day's run or ride (`--off` removes it) |
| `./wp swap sat ftp-test-20` | Test your FTP; also `ftp-test-ramp`, and `threshold-test-run` for pace and heart rate |
| `./wp switch fri sat` | Exchange two whole days |
| `./wp move sat sun --slot run` / `./wp skip fri` / `./wp add sun mobility` | Move, drop or add one session |
| `./wp feel tired` / `./wp feel tired --evening` | Morning and evening check-in: fresh, normal, tired or exhausted |
| `./wp trip 2027-01-09 2027-01-10 --run --flight long --zones 6 --show` | Plan around days away; `--show` only shows it. Undo with `./wp cancel-trip 2027-01-09` |
| `./wp adjusted` | End the easy days after a change of time zone |
| `./wp rest-day wed` / `./wp train-anyway wed` | Clear a whole day / undo a rest day |
| `./wp check` / `./wp as-planned today` | Check the plan against your recovery, as after a sync / undo a harder session |
| `./wp refresh` | Re-plan the rest of the week from recorded load |

The fatigue test uses the duration and target set in Intervals.icu (Settings, sport, Submaximal Fatigue Test). It shows whether you are
fitter or tired; only the FTP and threshold tests are meant for resetting zones.

### Every week

`./wp next` reviews this week and generates the following one from the annual plan, limited by your last four weeks of load.

### Other sport, illness, gym

| Command | Effect |
|---|---|
| `./wp log squash 60 8` | Unplanned session: minutes, then RPE 1-10. Add `--tracked` if Intervals.icu already shows a load |
| `./wp sick [--fever] [--date mon]` | Rest now. `./wp well` when symptoms are gone |
| `./wp sick --date 2027-01-04 --until 2027-01-08` | Record an illness that is over |
| `./wp gym` | Fill in today's gym session: `135x8 135x7 @8`, bodyweight `bwx6` |
| `./wp lift bench 135x8 135x8` | Log one exercise |
| `./wp start-over` | Delete all upcoming planned workouts and generate this week again |
| `./wp unlog today` | Remove that day's gym and sport logs |
| `./wp lifts` / `./wp blocks` | Current weights / how the gym work changes through the plan |

`./wp status`, `./wp plan --details` and `./wp evaluate` show fitness, the schedule, and weekly targets against planned volume.

## Running the server

`./deploy/install.sh` installs the `workout-planner` systemd service, which starts at boot and restarts after a crash. Run it again after
changing the code, `config.toml`, `config.local.toml` or `.env`: the service uses its own copy in `/opt/workout-planner` and keeps its data in `/var/lib/workout-planner`.
It runs as the user `workout-planner`, which cannot read home folders or `/mnt`, use Docker, or change its own code.

`deploy/workout-planner.nft` keeps the planner and its tunnel from opening connections to the home network or to other services on this machine, so a break-in would stay inside them.
Once a day the planner asks [OSV](https://osv.dev) whether an installed Python package has a known security problem and shows the answer in Settings. New versions of `cloudflared` install themselves and restart the tunnel.

- Open `http://<its address>:8090` from the home network.
- Sign in with your Intervals.icu athlete ID and API key (Intervals.icu: Settings, Developer Settings). Intervals.icu confirms whose key it is, and
  it is kept in `logins/<athlete>.json` in the data folder, readable by the server's user only. After changing the key there, sign in again; that signs your other devices out.
- `WP_ATHLETES=i123456,i234567` in `.env` names who may sign in. Without it, anyone who can open the page and has an Intervals.icu account
  gets a planner of their own. To shut someone out, take them off the list and run `install.sh`; to delete their data too, see Data below.
- Ten wrong sign-ins from one address block it for 15 minutes.
- A sign-in lasts 90 days. To end every one at once, say after losing a device, remove the `WP_SESSION_SECRET` line from `.env` and run `install.sh`, which makes a new one.
- Optional "Sign in with Intervals.icu" button (it also offers Strava), once an app is approved: apply at https://intervals.icu/oauth/apply, register
  `https://<domain>:8443/oauth/callback` and `https://<public>/oauth/callback` (website `https://<domain>:8443`, privacy policy `https://<domain>:8443/privacy`), put
  `INTERVALS_CLIENT_ID` and `INTERVALS_CLIENT_SECRET` in `.env` and restart. Intervals.icu only accepts `https` addresses (or
  `http://localhost`), so set up the certificate below first.
- `.env` keeps what belongs to the server: `WP_SESSION_SECRET` and `DUCKDNS_TOKEN`.
- Logs: `journalctl -u workout-planner -f`. Restart: `sudo systemctl restart workout-planner`.
- API: the same actions under `/api`, with your athlete ID and API key as HTTP Basic sign-in (`curl -u i123456 https://<domain>:8443/api/view` asks for the key), after signing in on the page once. Interactive reference at `/docs` once signed in.
- The page, the API and `./wp` share `workout_planner/actions.py` and the same data, so they can be mixed freely.
- HTTPS: set `domain` in `config.local.toml` to a DuckDNS name that points to this machine's home address, put `DUCKDNS_TOKEN` in `.env`, and run
  `python -m workout_planner.tls --agree` once as the service's user (see Data below; this accepts the Let's Encrypt terms), then restart. The page moves to
  `https://<domain>:8443`, port 8090 only redirects there, and the service renews the certificate itself. The router may have to allow this
  machine's address under its DNS rebind protection. If the name does not resolve, `https://<its address>:8443` still works after a browser warning.
- From outside: `public` in `config.local.toml` names an address that reaches the planner through a Cloudflare Tunnel, `deploy/workout-planner-tunnel.service`.
  Never forward ports on the router. Cloudflare asks for a login first (Zero Trust, Access controls, an Allow policy lists the emails), and the
  tunnel refuses whatever did not pass it, except the phone's `/apple-health`. To let someone else in, add their email there and their athlete ID to `WP_ATHLETES`.
  Its settings follow `deploy/tunnel.example.yml`, installed as `/etc/cloudflared/workout-planner.yml`; its key is `/etc/cloudflared/workout-planner.json`, readable by root only. Never commit either.
  At Cloudflare also turn on Always Use HTTPS, a minimum TLS version of 1.2, DNSSEC, and a rate limiting rule for `/apple-health` (30 requests in 10 seconds is plenty for the Shortcut).
  Delete the API token that `cloudflared login` leaves behind; the tunnel does not need it.
  To close the door: `sudo systemctl disable --now workout-planner-tunnel`. The home address keeps working.

## Data limits

- Intervals.icu withholds Strava-sourced activity details from its API. Weekly totals and daily load still come through.
- Gym sessions and some sports arrive without a load. `refresh` points them out.
- Apple Health cannot be read from Linux or from a web page; the Shortcut above sends it. What Intervals.icu has itself is used first.
- Wahoo sends Intervals.icu workouts only, and [its API](https://cloud-api.wahooligan.com/) has no HRV, resting HR or readiness.
- Planned gym and mobility sessions do not show among Wahoo's planned workouts: [its plan format](https://cloud-api.wahooligan.com/docs/plan-json-format.pdf) knows only biking and running. Open them in the planner or Intervals.icu.
- Weather comes from Open-Meteo, which receives only the approximate location.

## Data

`/var/lib/workout-planner/athletes.parquet` holds one row per athlete, written with pyarrow and read with DuckDB. Parquet suits few large files, so there is one, rewritten whole
on every change with zstd in a single row group (up to 122,880 rows). It is replaced in one step, so a crash cannot leave half a file. To look inside:

    sudo /opt/workout-planner/.venv/bin/python -c "import duckdb; duckdb.sql(\"SELECT athlete, until, len(lifts) AS lifts FROM '/var/lib/workout-planner/athletes.parquet'\").show()"

To remove an athlete, with the service stopped, delete their file in `/var/lib/workout-planner/logins` and their row. Commands like this one run as the service's user:

    cd /opt/workout-planner && sudo -u workout-planner env WP_DATA=/var/lib/workout-planner .venv/bin/python -c "from workout_planner import state; state.remove('i123456')"

Everything passed around or stored is a Pydantic model in `workout_planner/models.py`, on three bases: `Frozen` (cannot change), `Record` (edited in place, each
change checked) and `Remote` (from Intervals.icu; unknown fields ignored). The Parquet columns are derived from `State`, so a new field there is all it takes.

Where things are: `planner.py` builds the season, `library.py` the workouts, `strength.py` the gym; `app.py` applies changes, illness, fatigue and recovery in order; `sync.py` writes the
calendar; `dashboard.py` scores and `today.py` draws the Today tab; `service.py` is the API and `page.py` the other tabs.

Tests: `.venv/bin/python -m pip install -e '.[web,dev]'`, then `.venv/bin/python -m pytest -q`.
