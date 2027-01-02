"""The web page. It shows actions.view() and calls the same actions as the CLI and the API."""
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import Request
from nicegui import app, run, ui

from . import actions as do
from . import advisories, health, service, shortcut, today, weather
from .config import load_config
from .models import Draft, DraftSet, SignUp, TripForm

ICON = {"Run": "directions_run", "Ride": "directions_bike", "WeightTraining": "fitness_center", "Workout": "self_improvement"}
SESSION = {"push": "Push + core", "pull": "Pull + deadlift", "legs": "Runner's legs"}
SIZE = {"easy-run": ("minutes", "miles"), "long-run": ("miles",), "strides": ("minutes",), "hill-sprints": ("minutes",), "easy-ride": ("minutes",),
        "tempo-ride": ("minutes",), "fatigue-test-run": ("minutes", "miles"), "fatigue-test-ride": ("minutes",), "mobility": ("minutes",)}
SOURCE = {"plan": "Your Intervals.icu targets next to what this planner schedules.",
          "recent": "There is no annual plan in your Intervals.icu calendar, so the targets grow gently from your last four weeks. "
                    "Add a plan with weekly Run and Ride load targets there and it is used instead."}
WEEKDAYS = dict(enumerate(("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")))
INDOORS = (*[k for k in SIZE if k != "mobility"], "vo2-run", "vo2-4x4", "vo2-5x3", "speed-30s", "hill-sprints", "tempo-run", "threshold-run", "threshold-long", "half-pace", "hills",
           "vo2-ride", "threshold-ride", "threshold-test-run", *do.FTP)
SHORTCUT = shortcut.NAME
# What to ask the Health app for: (heading, its name there, filter)
RECENT, LAST = "Start Date is in the last 14 days", "no date filter; Sort by Start Date, Latest First; Limit 1"
HEALTH = (("sleep", "Sleep", RECENT), ("hrv", "Heart Rate Variability", RECENT), ("resting_hr", "Resting Heart Rate", RECENT))
MORE_HEALTH = (("respiration", "Respiratory Rate", RECENT), ("oxygen", "Blood Oxygen or Oxygen Saturation", RECENT), ("wrist_temp", "Wrist Temperature", RECENT),
               ("steps", "Steps", RECENT + "; Group By Day"), ("active_energy", "Active Energy or Active Calories", RECENT + "; Group By Day"),
               ("exercise", "Exercise Minutes or Exercise Time", RECENT + "; Group By Day"), ("daylight", "Time in Daylight", RECENT + "; Group By Day"),
               ("walking_hr", "Walking Heart Rate Average", RECENT), ("vo2max", "Cardio Fitness or VO2 Max", LAST), ("weight", "Weight", LAST))
LOCATION = """
Your phone's clock already shows a change of time zone. With its location the planner also notices a long journey within one zone. Add this at the very end of your **{name}** Shortcut:

1. **Get Current Location**.
2. **Text**, with the word `location` on the first line, and on the second line three variables with `|` between them:
   **Current Date** (date format **ISO 8601** with **Include Time** on), then **Current Location** set to **Latitude**, then **Current Location** set to **Longitude**.
3. Hold the last **Get Contents of URL** in your Shortcut, choose **Duplicate**, drag the copy to the end, and set its `data` field to the new Text.

Run it once and choose **Always Allow** or **While Using** when iOS asks for your location. The planner rounds the position to about 10 km and keeps only the latest one.

After 3 or more time zones, nothing hard is planned for a day per zone going east and half a day per zone going west, at most 4 days. After 2000 km within a zone it is one day.
**Train as planned** on the Plan page ends it early. Every **Get Contents of URL** in the Shortcut has to send to `{url}`; an address that works only at home reports a journey when you are back.
"""
ONE_SOURCE = ("**Count each step once.** Shortcuts adds up what your watch and your iPhone recorded. In Find Health Samples for steps, active energy and exercise, "
              "press **Add Filter** and set **Source** to your Apple Watch. Keep the filters on **All** and **Group By Day** as it is. "
              "Then compare one day with the Health app.")
READY = """
The file below is the finished Shortcut. Apple only accepts it after a Mac has signed it, once. It sends your Health data and opens nothing.

**1. On the Mac,** press **Download the Shortcut**, then run this in Terminal:

```
shortcuts sign --mode anyone --input ~/Downloads/planner-health-unsigned.shortcut --output ~/Desktop/"{name}.shortcut"
```

**2. Send it to the iPhone.** AirDrop *{name}* from the Desktop and open it in Shortcuts.

**3. Paste your key when it asks.** Press **Create key** here on the phone first and copy it.

**4. Check the types before the first run.** Open the Shortcut and look at the **Type** in each Find Health Samples. Weight and Cardio Fitness must not say **Steps**. Where one does, tap it and pick the right type, or your step count is saved in its place.

**5. Prepare the iPhone.** In Settings, Apps, Shortcuts, Advanced, turn on **Allow Sharing Large Amounts of Data** (Settings, Shortcuts on older versions).

**6. Run it once** with the phone unlocked. Allow each kind of Health data, and choose **Always Allow** for the planner's address.

**7.** {one_source}

**8. Let it run by itself.** Shortcuts, Automation, **+**, **App**: pick an app you open every morning, **Is Opened**, **Run Immediately**, then this Shortcut. **Sync Health** on the Today page runs it as well.

The line above shows when data last arrived. If a kind says there are no samples although the Health app has some, open the Shortcut, tap the **Type** in its Find Health Samples and pick it from the list again: that sets the name your iOS version uses. Also check that Shortcuts may read it (Health, your picture, Apps, Shortcuts). Delete the part for a kind your Health app has no data for, as an empty one stops the rest.
"""
GUIDE = """
**1. Make the Shortcut.** In the Shortcuts app press **+** and name it **{name}** (exactly, the Sync Health button looks for it).

**2. Ask for the data.** Add the action **Find Health Samples** once for each of these, and set its filter to *{recent}*:

{first}

Rename each result (tap it, then Rename) to its heading, so you can tell them apart. Allow access when iOS asks.

**3. Put it in one text.** Add a **Text** action and type the lines below. What is in [brackets] is not typed: insert that result as a variable, tap it, and choose the property. For each date also choose the date format **ISO 8601** with **Include Time** on.

```
sleep
[sleep: Start Date]
[sleep: End Date]
[sleep: Value]
hrv
[hrv: Start Date]
[hrv: Value]
resting_hr
[resting_hr: Start Date]
[resting_hr: Value]
```

**4. Send it.** Add **Get Contents of URL** with the address `{url}`. Open its details and set:

- Method: **POST**
- Headers: add `Authorization` with the value `Bearer ` (and a space), followed by your key
- Request Body: **JSON**, with one **Text** field named `data` that holds the Text from step 3

**5. See the answer.** Add **Show Notification** with *Contents of URL*. Run it once. It says what was saved, or which line it could not read.

**6. Let it run by itself.** Shortcuts, Automation, **+**, **App**: pick an app you open every morning, **Is Opened**, **Run Immediately**, then this Shortcut. A fixed time works badly, as iOS hides Health data while the phone is locked.

**More data, once that works.** Each of these is one more Find Health Samples and three more lines in the text (heading, Start Date, Value). Leave out what your Health app has no data for: an empty result can stop a Shortcut.

{more}

{one_source}

Each run sends the last 14 days again, so missed days fill themselves in.
"""
# After each draw of the plan: go to today's card, or back to where the reader was. The button shows while today is out of sight.
TO_TODAY = "document.querySelector('.day.now')?.scrollIntoView({block: 'start', behavior: '%s'})"
SETTLE = """(() => { const now = document.querySelector('.day.now'), back = document.querySelector('.back'); if (!now || !back) return;
  const to = %s; if (to === null) now.scrollIntoView({block: 'start'}); else window.scrollTo(0, to);
  new IntersectionObserver(e => back.classList.toggle('on', !e[e.length - 1].isIntersecting), {rootMargin: '-60px 0px 0px 0px'}).observe(now); })()"""
CSS = """
.nicegui-content{padding:0;gap:0}
.page{width:100%;max-width:1320px;margin:0 auto;padding:16px}
.days{display:grid;gap:12px;width:100%;grid-template-columns:repeat(auto-fill,minmax(min(100%,380px),1fr));align-items:start}
.day{border:1px solid #8883;border-radius:12px;padding:12px 14px;width:100%}
.day.now{border:2px solid var(--q-primary)}
.session{border-top:1px solid #8882;padding-top:8px;width:100%}
.muted{opacity:.7;font-size:13px}
.day.now{scroll-margin-top:12px}
.back{position:fixed!important;right:16px;bottom:16px;z-index:5;opacity:0;pointer-events:none;transition:opacity .2s}.back.on{opacity:1;pointer-events:auto}
.words{white-space:pre-wrap;font-size:14px}
.q-btn{text-transform:none}
.month{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:6px;width:100%}
.cell{border:1px solid #8883;border-radius:8px;padding:6px;min-height:96px;cursor:pointer;font-size:13px;overflow-wrap:anywhere}
.cell.now{border:2px solid var(--q-primary)}.cell.other{opacity:.5}
.item{border-left:3px solid #8888;padding-left:6px;margin-top:4px}.item.done{border-color:var(--q-primary)}
.when .far{display:none}
@media(max-width:800px){.month{grid-template-columns:1fr}.cell{min-height:0;font-size:14px}.cell.empty,.cell.other,.weekday{display:none}.when .far{display:inline}}
.nicegui-markdown{overflow-wrap:anywhere}.nicegui-markdown pre{white-space:pre-wrap}
@media(min-width:801px){.phone{display:none}}
@media(max-width:480px){.q-tab{padding:0 8px}}
.count{width:62px}.count .q-field__control{padding:0 4px}.count input{text-align:center;-moz-appearance:textfield}
.count input::-webkit-inner-spin-button{display:none}
.savebar{position:sticky;bottom:0;padding:12px 0;z-index:1}
"""


def nice(d):
    return f"{d:%a} {d.day} {d:%b}"


def dates(a, b):
    return nice(a) if a == b else f"{a:%a} {a.day}{'' if a.month == b.month else f' {a:%b}'} to {nice(b)}"


def did(a):
    facts = [f"{a.miles:g} mi"] if a.miles else []
    facts += [f"{a.minutes} min"] if a.minutes else []
    facts += [f"{a.pace}/mi"] if a.pace else []
    facts += [f"{a.watts:.0f} W"] if a.watts else []
    facts += [f"{a.hr:.0f} bpm"] if a.hr else []
    facts += [f"load {a.load:.0f}"] if a.load else []
    return "Done: " + ", ".join(facts) if facts else f"Recorded at {a.at}"


def slept(v):
    h = v.health
    if not h:
        return "No sleep from Apple Health for last night yet."
    facts = [f"{h.sleep // 60:.0f} h {h.sleep % 60:.0f} min asleep"]
    facts += [f"HRV {h.hrv:.0f} ms"] if h.hrv else []
    facts += [f"resting HR {h.resting_hr:.0f}"] if h.resting_hr else []
    return ("Last night: " if v.health_day == v.today else f"Night to {nice(v.health_day)}: ") + ", ".join(facts)


def tid(e, name):
    return e.props(f'data-testid="{name}"')


class Page:
    def __init__(self, athlete, origin=""):
        self.origin = origin
        self.athlete = athlete           # fixed for the life of the page, whoever signs in on this browser next
        self.v, self.mark, self.busy = None, None, False
        self.span = 60                   # days in the trend chart

    # ---------- talking to the planner ----------

    async def load(self, fresh=False):
        try:
            self.mark = service.stamp(self.athlete)
            self.v = await run.io_bound(service.view, self.athlete, *[-1] * fresh)         # -1: whatever its age, not the kept copy
        except Exception as e:
            self.body.clear()
            with self.body:
                ui.label("Could not load your plan.").classes("text-lg")
                ui.label(str(e)).classes("muted")
                ui.button("Try again", on_click=lambda: self.load())
            return
        await self.redraw()

    async def watch(self):
        """Pick up changes made in the terminal, a new day and, on the Today and Plan tabs, newly recorded activities."""
        if not self.v or self.busy:
            return
        if service.stamp(self.athlete) != self.mark:
            return await self.load()
        if self.tab in ("Today", "Plan"):
            try:
                v = await run.io_bound(service.view, self.athlete)
            except Exception:
                return                       # keep what is on screen; the next round tries again
            if v != self.v and not self.busy and self.tab in ("Today", "Plan"):
                self.v = v
                await self.redraw()

    async def do(self, action, *args, dialog=None, **kwargs):
        """Run an action, say what happened, redraw. Returns True if it was done."""
        with self.host:              # the pressed button is gone after a redraw; this element stays
            return await self._do(action, *args, dialog=dialog, **kwargs)

    async def _do(self, action, *args, dialog, **kwargs):
        if self.busy:
            return ui.notify("Still working on the last change")
        self.busy = True
        self.bar.set_visibility(True)
        try:
            out = await run.io_bound(service.perform, self.athlete, action, *args, **kwargs)
        except do.Refused as e:
            self.finish()
            if e.can_force and await self.ask(str(e).removesuffix(" You can force it."), "Move anyway"):
                return await self._do(action, *args, dialog=dialog, **{**kwargs, "force": True})
            if not e.can_force:
                ui.notify(str(e), type="warning", multi_line=True, timeout=7000)
            return False
        except Exception as e:
            self.finish()
            ui.notify(f"That did not work: {e}", type="negative", multi_line=True, timeout=0, close_button="Close")
            await self.load()                # part of it may have been saved
            return False
        if dialog:
            dialog.close()
        await self.load()
        self.finish()
        changed = out.counts.create + out.counts.update + out.counts.remove
        ui.notify(f"{out.message}\n" + (f"Calendar: {changed} change{'s' if changed != 1 else ''} written" if out.written else
                                          "Saved here. Press Upload to write it to Intervals.icu"),
                  type="positive", multi_line=True, timeout=5000, classes="words")
        for p in out.problems:
            ui.notify(p, type="negative", multi_line=True, timeout=0, close_button="Close")
        return True

    @property
    def store(self):
        """Unsaved typing, kept per browser and athlete."""
        return app.storage.user.setdefault(self.athlete, {})

    def finish(self):
        self.busy = False
        self.bar.set_visibility(False)

    async def start_over(self):
        if await self.ask("Delete every upcoming workout this planner put on your calendar, including your swaps and moves, "
                          "and generate this week again?\n\nYour annual plan, completed workouts and logs stay.", "Delete and generate"):
            await self.do(do.start_over)

    async def ask(self, text, yes):
        with self.host, ui.dialog() as d, ui.card():
            ui.label(text).classes("words")
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: d.submit(False)).props("flat")
                tid(ui.button(yes, on_click=lambda: d.submit(True)), "confirm")
        ok = await d
        d.delete()
        return ok

    # ---------- layout ----------

    def build(self):
        ui.colors(primary="#138A6B")     # readable on the dark page and under white text
        ui.add_css(CSS + today.CSS)
        ui.dark_mode(True)
        with ui.header().classes("items-center justify-between py-2"):
            ui.label("Workout planner").classes("text-lg font-medium")
            with ui.row().classes("items-center gap-1"):
                tid(ui.label(self.athlete).classes("text-sm"), "athlete")
                ui.button(icon="logout", on_click=lambda: ui.navigate.to("/logout")).props('flat round color=white aria-label="Sign out"')
        self.bar = ui.linear_progress(show_value=False).props("indeterminate").classes("fixed top-0 left-0 z-top")
        self.bar.set_visibility(False)
        with ui.tabs().props("no-caps").classes("w-full") as self.tabs:
            for name, icon in (("Today", "speed"), ("Plan", "event"), ("Calendar", "calendar_month"), ("Gym", "fitness_center"), ("Log", "edit_note"), ("Season", "timeline"), ("Settings", "tune")):
                tid(ui.tab(name, icon=icon), "tab-" + name.lower())
        self.host = ui.element("div")        # dialogs live here, so a redraw does not remove them
        self.body = ui.element("div").classes("page")
        with self.body, ui.row().classes("items-center"):
            ui.spinner()
            ui.label("Loading your plan")
        self.tab = "Today"

        async def changed(e):
            self.tab = e.value
            if self.v:
                self.draw()
                if self.tab == "Plan" and self.v.signed_up and self.v.approved:      # a new plan starts at the top, with its Upload button
                    self.settle()
                else:
                    self.host.client.run_javascript("window.scrollTo(0, 0)")
        self.tabs.on_value_change(changed)
        self.tabs.set_value("Today")
        ui.timer(0.1, self.load, once=True)
        ui.timer(30, self.watch)

    def settle(self, at=None):
        """at: a scroll position to return to; without one, today's card."""
        self.host.client.run_javascript("setTimeout(() => %s, 60)" % (SETTLE % ("null" if at is None else at)))

    async def redraw(self):
        """Draw again without losing the reader's place."""
        try:
            at = await self.host.client.run_javascript("window.scrollY", timeout=2)
        except TimeoutError:
            at = 0
        self.draw()
        self.settle(at or 0) if self.tab == "Plan" else self.host.client.run_javascript(f"window.scrollTo(0, {at or 0})")

    def draw(self):
        self.body.clear()
        with self.body:
            getattr(self, "draw_" + self.tab.lower())()

    async def reload(self):
        self.bar.set_visibility(True)
        await self.load(fresh=True)
        self.bar.set_visibility(False)

    def draw_today(self):
        if not self.v.signed_up:
            return self.draw_plan()          # the set-up form
        today.draw(self)

    # ---------- plan ----------

    def draw_plan(self):
        v = self.v
        if not v.can_run:
            tid(ui.label("Intervals.icu has no running threshold pace for you, so no runs are planned. Set it there under Settings, Run, "
                         "then press Refresh week.").classes("mb-3 text-negative"), "no-pace")
        if not v.signed_up:
            return self.draw_settings()
        monday = v.today - timedelta(v.today.weekday())
        with ui.row().classes("w-full gap-2 mb-3"):
            tid(ui.button("Refresh week", icon="refresh", on_click=lambda: self.do(do.refresh)), "refresh")
            tid(ui.button("Next week", icon="date_range", on_click=lambda: self.do(do.next_week)).props("outline"), "next")
            tid(ui.button("Travel", icon="luggage", on_click=lambda: self.travel()).props("outline"), "travel")
            tid(ui.button("Upload", icon="cloud_upload", on_click=lambda: self.do(do.upload)).props("outline"), "upload")
            tid(ui.button("Start over", icon="restart_alt", on_click=self.start_over).props("flat color=negative"), "start-over")
        if not v.approved:
            tid(ui.label("Nothing is on your Intervals.icu calendar yet. Look it over, then press Upload.").classes("mb-2 font-medium"), "not-uploaded")
        if any(not s.end for s in v.sick):
            ui.label("You are marked as ill. Mark yourself well on the Log tab when symptoms are gone.").classes("mb-2 text-negative")
        for t in v.trips:
            if t.end >= v.today:
                with tid(ui.row().classes("w-full items-center gap-x-2 gap-y-0 mb-2"), f"trip-{t.start}"):
                    ui.icon("luggage").classes("text-xl")
                    ui.label(f"Away {dates(t.start, t.end)}")
                    tid(ui.button("Edit", on_click=lambda t=t: self.travel(t)).props("flat dense"), f"trip-edit-{t.start}")
                    tid(ui.button("Cancel trip", on_click=lambda t=t: self.cancel_trip(t)).props("flat dense"), f"trip-cancel-{t.start}")
        if v.shift:
            with tid(ui.row().classes("w-full items-center gap-x-2 gap-y-0 mb-2"), "shift"):
                ui.label(v.shift).classes("words")
                tid(ui.button("Train as planned", on_click=lambda: self.do(do.adjusted)).props("flat dense"), "adjusted")
        if v.health_key or v.health:
            with tid(ui.row().classes("w-full items-center gap-x-3 gap-y-1 mb-3"), "health"):
                ui.label(slept(v)).classes("muted")
                if v.health_key:
                    tid(ui.link("Sync Health", f"shortcuts://run-shortcut?name={quote(SHORTCUT)}").classes("phone"), "sync-health")
        if v.notes:
            with ui.expansion(f"{len(v.notes)} automatic adjustments", icon="tune").classes("w-full mb-2"):
                for n in v.notes:
                    ui.label(n).classes("words")
        weather = {w.day: w for w in v.weather}
        week_ago = monday - timedelta(7)           # last week too, to look back at
        first, last = min([monday, *(d for d in (*(s.day for s in v.sessions), *v.actual) if d >= week_ago)]), v.until
        with ui.element("div").classes("days"):
            for n in range((last - first).days + 1):
                day = first + timedelta(n)
                here = [s for s in v.sessions if s.day == day]
                extra = [a for a in v.unplanned if a.day == day]
                if day >= v.today or here or extra or v.actual.get(day):
                    self.draw_day(day, here, extra, weather.get(day))
        tid(ui.button("Today", icon="today", on_click=lambda: ui.run_javascript(TO_TODAY % "smooth")).props("rounded").classes("back"), "back-today")

    def draw_day(self, day, sessions, extra, w):
        v = self.v
        with tid(ui.element("div").classes("day" + (" now" if day == v.today else "")), f"day-{day}"):
            with ui.row().classes("w-full items-center justify-between no-wrap"):
                with ui.column().classes("gap-0"):
                    ui.label(nice(day) + (" (today)" if day == v.today else "")).classes("font-medium")
                    if w:
                        ui.label(f"{w.low} to {w.high} °C, rain {w.rain}%").classes("muted")
                    if day in v.forecast:
                        tid(ui.label(f"Form going in {v.forecast[day]:+d}%").classes("muted"), f"form-{day}")
                    if v.actual.get(day):
                        ui.label(f"Recorded load {v.actual[day]:.0f}").classes("muted")
                if v.today <= day and any(s.kind != "rest" and not s.done for s in sessions):
                    tid(ui.button(icon="hotel", on_click=lambda: self.do(do.rest_day, day)).props(f'flat round aria-label="Make {nice(day)} a rest day"'), f"rest-{day}")
                if v.today <= day:
                    tid(ui.button(icon="add", on_click=lambda: self.choose(day)).props(f'flat round aria-label="Add a session on {nice(day)}"'), f"add-{day}")
            out, sessions = [s for s in sessions if s.kind == "rest"], [s for s in sessions if s.kind != "rest"]
            if r := v.rests.get(day):
                with tid(ui.column().classes("session gap-1 mt-2"), f"restday-{day}"):
                    with ui.row().classes("w-full items-center no-wrap gap-2"):
                        ui.icon("hotel").classes("text-xl")
                        ui.label("Full rest day").classes("grow")
                        if day >= v.today:
                            tid(ui.button("Train anyway", on_click=lambda: self.do(do.train_anyway, day)).props("flat dense no-caps"), f"train-{day}")
                    ui.label(f"Why: {r.why}. {r.about}").classes("muted words")
                    self.draw_left_out(day, out)
            elif (trip := next((t for t in v.trips if t.start <= day <= t.end), None)) and not sessions:
                with tid(ui.column().classes("session gap-1 mt-2"), f"away-{day}"):
                    with ui.row().classes("w-full items-center no-wrap gap-2"):
                        ui.icon("luggage").classes("text-xl")
                        ui.label("Travelling" if day in (trip.start, trip.end) else "Away").classes("grow")
                    if day >= v.today and not extra:
                        ui.label("No training planned. Anything you record will still count.").classes("muted")
                    if day >= v.today:
                        with ui.row().classes("gap-2"):
                            if v.can_run:
                                tid(ui.button("Add a run", on_click=lambda: self.choose(day)).props("flat dense"), f"away-run-{day}")
                            tid(ui.button("Add gym", on_click=lambda: self.choose(day, "push")).props("flat dense"), f"away-gym-{day}")
                    self.draw_left_out(day, out)
            elif out:                                # one card, however many sessions were skipped
                full = not sessions and not extra and not v.actual.get(day)
                with tid(ui.column().classes("session gap-1 mt-2"), f"left-out-{day}"):
                    if full:
                        with ui.row().classes("w-full items-center no-wrap gap-2"):
                            ui.icon("hotel").classes("text-xl")
                            ui.label("Full rest day").classes("grow")
                    self.draw_left_out(day, out)
            elif not sessions and not extra:
                ui.label("Full rest day" if day.weekday() == v.settings.days.rest else "Nothing planned").classes("muted")
            for s in sessions:
                self.draw_session(s)
            for a in extra:
                with ui.column().classes("session gap-0 mt-2"):
                    ui.label(a.name)
                    self.draw_done(a)

    def draw_left_out(self, day, out):
        for s in out:
            with ui.row().classes("w-full items-center justify-between no-wrap gap-2"):
                ui.label(f"{'Skipped' if s.chosen else 'Left out'}: {'extra session' if s.slot.startswith('extra') else s.slot}").classes("muted")
                if day >= self.v.today:
                    tid(ui.button("Change", on_click=lambda s=s: self.change(s)).props("flat dense"), f"change-{s.day}-{s.slot}")

    def draw_done(self, a):
        with tid(ui.row().classes("items-center gap-1 no-wrap"), f"done-{a.id}"):
            ui.icon("check_circle", color="primary")
            ui.link(did(a), f"https://intervals.icu/activities/{a.id}", new_tab=True).classes("text-sm")

    def draw_session(self, s):
        with tid(ui.column().classes("session gap-1 mt-2"), f"session-{s.day}-{s.slot}"):
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                ui.icon(ICON.get(s.sport, "event")).classes("text-xl")
                with ui.column().classes("gap-0 grow"):
                    ui.label(s.name)
                    facts = [f"{s.minutes} min"] if s.minutes else []
                    facts += [f"{s.miles:g} mi"] if s.miles else []
                    facts += [f"load {s.load}"] if s.load else []
                    facts += ["hard"] if s.hard else []
                    facts += ["your change"] if s.chosen else []
                    facts += ["logged"] if s.logged else []
                    if facts:
                        ui.label(("Planned: " if s.done else "") + ", ".join(facts)).classes("muted")
                    if s.trip:
                        ui.label(s.trip + ".").classes("muted")
                    if s.harder:
                        with ui.row().classes("items-center gap-1"):
                            ui.label(f"Made harder: {s.harder}").classes("muted")
                            tid(ui.button("Keep as planned", on_click=lambda: self.do(do.as_planned, s.day)).props("flat dense no-caps"), f"as-planned-{s.day}")
                    if s.done:
                        self.draw_done(s.done)
                if not s.done and (s.day >= self.v.today or not s.logged):
                    tid(ui.button("Change", on_click=lambda: self.change(s)).props("flat dense"), f"change-{s.day}-{s.slot}")
            with ui.expansion("Details").props("dense").classes("w-full"):
                ui.label(s.description).classes("words")

    def picker(self, day, submit, label, name, first="easy-run"):
        """Choose a workout and only the sizes that apply to it."""
        about = {o.id: o.about.split("; --")[0].split(", default")[0].replace("--miles", "by distance") for o in self.v.options}
        options = {k: f"{k.replace('-', ' ').capitalize().replace('Ftp', 'FTP')}: {t}" for k, t in about.items() if name == "swap" or k != "rest"}
        pick = tid(ui.select(options, value=first, label="Workout").classes("w-full"), name + "-choice")
        with ui.row().classes("w-full items-center"):
            minutes = tid(ui.number("Minutes", min=10, max=300, precision=0).classes("w-24"), name + "-minutes")
            miles = tid(ui.number("Miles", min=1, max=20, step=0.5).classes("w-24"), name + "-miles")
            where = tid(ui.toggle({None: "By weather", True: "Indoor", False: "Outdoor"}, value=None).props("no-caps dense"), name + "-where")

        def fit():
            minutes.set_visibility("minutes" in SIZE.get(pick.value, ()))
            miles.set_visibility("miles" in SIZE.get(pick.value, ()))
            where.set_visibility(pick.value in INDOORS)
        pick.on_value_change(fit)
        fit()

        async def go():
            size = SIZE.get(pick.value, ())
            await submit(pick.value, int(minutes.value) if "minutes" in size and minutes.value else None,
                         miles.value if "miles" in size and miles.value else None, where.value if pick.value in INDOORS else None)
        tid(ui.button(label, on_click=go), name + "-go")

    def popup(self, title):
        with self.host:
            d = ui.dialog().on_value_change(lambda e: e.value or d.delete())
        with d, ui.card().classes("w-full gap-3"):
            with ui.row().classes("w-full items-center justify-between no-wrap"):
                ui.label(title).classes("text-lg font-medium")
                ui.button(icon="close", on_click=d.close).props('flat round dense aria-label="Close"')
        d.open()
        return d

    async def cancel_trip(self, t):
        if await self.ask(f"Cancel the trip of {dates(t.start, t.end)} and put the remaining sessions back?", "Cancel trip"):
            await self.do(do.cancel_trip, str(t.start))

    def travel(self, t=None):
        """The trip form, then what it would change. Nothing is saved before Save trip."""
        d = self.popup("Going away?")
        old = t or TripForm(start=self.v.today + timedelta(1), end=self.v.today + timedelta(1))
        with d.default_slot.children[0]:
            form, result = ui.column().classes("w-full gap-3"), ui.column().classes("w-full gap-3")
        with form:
            ui.label("What matters most moves to other days and the rest is left out. Rides are left out too, as your bike stays home.").classes("muted")
            with ui.row().classes("w-full gap-3"):
                day = lambda label, value, name: tid(ui.input(label, value=str(value)).props("type=date stack-label").classes("grow"), name)
                start, end = day("First day away", old.start, "trip-start"), day("Last day away", old.end, "trip-end")
            start.on_value_change(lambda e: end.set_value(e.value) if e.value and (not end.value or end.value < e.value) else None)
            can_run = tid(ui.checkbox("I can run there", value=old.run), "trip-run")
            gym = tid(ui.checkbox("I can use a gym there", value=old.gym), "trip-gym")
            flying = tid(ui.checkbox("I'm flying", value=bool(old.flight)), "trip-flying")
            with ui.column().classes("w-full gap-2").bind_visibility_from(flying, "value"):
                flight = tid(ui.select({"short": "Under 3 hours", "long": "3 hours or more"}, value=old.flight or "short", label="Longest flight").classes("w-full"), "trip-flight")
                hours = {0: "Same as home"} | {n * s: f"{n} h {'ahead' if s > 0 else 'behind'}" for s in (1, -1) for n in range(1, 13)}
                zones = tid(ui.select(hours, value=old.zones, label="Time there").classes("w-full"), "trip-zones")
                ui.label("Long flights and time changes tire you, so the days after stay easy. How many is our cautious choice; "
                         "research gives no exact figure.").classes("muted")
            with ui.row().classes("w-full justify-end"):
                tid(ui.button("See changes", on_click=lambda: see()), "trip-see")
        result.set_visibility(False)

        async def see(reset=False):
            try:
                wanted = do.checked(TripForm, start=date.fromisoformat(start.value or ""), end=date.fromisoformat(end.value or ""), run=can_run.value, gym=gym.value,
                                    flight=flight.value if flying.value else None, zones=zones.value if flying.value else 0)
            except do.Refused as e:
                return ui.notify(str(e), type="warning")
            except ValueError:
                return ui.notify("Fill in both days.", type="warning")
            args = (wanted, t.start if t else None, reset)
            self.bar.set_visibility(True)
            try:
                plan = await run.io_bound(service.read, self.athlete, do.preview_trip, *args)
            except Exception as e:
                return ui.notify(str(e), type="warning", multi_line=True, timeout=7000)
            finally:
                self.bar.set_visibility(False)
            if result.is_deleted:
                return
            result.clear()
            with result, tid(ui.column().classes("w-full gap-2"), "trip-plan"):
                ui.label(f"Your plan around {dates(wanted.start, wanted.end)}").classes("font-medium")
                groups = (("Moved", plan.moved), ("Made easier", plan.easier), ("Left out", plan.left_out), ("Stays, as you chose it", plan.kept))
                for name, lines in groups:
                    if lines:
                        ui.label(name).classes("font-medium text-sm")
                        for x in lines:
                            ui.label(x).classes("muted")
                if plan.left_out:
                    ui.label("Left-out training is not made up later.").classes("text-sm")
                if plan.races:
                    ui.label(f"Your race stays in the plan: {', '.join(plan.races)}.").classes("text-negative text-sm")
                if plan.later:
                    ui.label("Weeks that are not planned yet are adjusted when you generate them.").classes("text-sm")
                elif not any(lines for _, lines in groups):
                    ui.label("These days are already clear. Save the trip so they stay that way.").classes("text-sm")
                if plan.mine and not reset:
                    with ui.column().classes("gap-1"):
                        ui.label(f"You moved {len(plan.mine)} session{'s' if len(plan.mine) != 1 else ''} yourself in these weeks. They stay where you put them.").classes("text-sm")
                        tid(ui.button("Plan those again too", on_click=lambda: see(True)).props("flat dense"), "trip-reset")
                with ui.row().classes("w-full justify-end"):
                    tid(ui.button("Back", on_click=lambda: (result.set_visibility(False), form.set_visibility(True))).props("flat"), "trip-back")
                    tid(ui.button("Save trip", on_click=lambda: self.do(do.save_trip, *args, dialog=d)), "trip-save")
            form.set_visibility(False)
            result.set_visibility(True)

    def choose(self, day, first="easy-run"):
        d = self.popup(f"Add a session on {nice(day)}")
        with d.default_slot.children[0]:
            self.picker(day, lambda *c: self.do(do.add, day, *c, dialog=d), "Add", "add", first if self.v.can_run or first != "easy-run" else "easy-ride")

    def change(self, s):
        v, day, slot = self.v, s.day, s.slot
        d = self.popup(f"{'Skipped ' + s.slot if s.kind == 'rest' else s.name}, {nice(day)}")
        with d.default_slot.children[0]:
            if day >= v.today:
                ui.label("Do something else").classes("font-medium")
                self.picker(day, lambda c, *size: self.do(do.swap, day, c, slot, *size, dialog=d), "Swap", "swap")
                if s.test:
                    ui.separator()
                    ui.label("Submaximal fatigue test").classes("font-medium")
                    ui.label("3 steady minutes after the warm-up. Done about weekly, it shows whether you are getting fitter or tired. "
                             "Wear your heart-rate strap.").classes("muted")
                    has = s.test == "added"
                    tid(ui.button("Remove the test" if has else "Add the test", icon="favorite",
                                  on_click=lambda: self.do(do.fatigue_test, day, slot, not has, dialog=d)).props("outline"), "test-go")
                ui.separator()
            ui.label("Another day").classes("font-medium")
            days = [v.today + timedelta(n) for n in range((v.until - v.today).days + 1)]
            to = tid(ui.select({x: nice(x) for x in days if x != day}, label="Day").classes("w-full"), "move-to")

            async def relocate(action, *args, **kw):
                if not to.value:
                    return ui.notify("Pick a day first", type="warning")
                await self.do(action, day, to.value, *args, dialog=d, **kw)
            with ui.row().classes("gap-2"):
                tid(ui.button("Move this session", on_click=lambda: relocate(do.move, slot)).props("outline"), "move-go")
                if day >= v.today:
                    tid(ui.button("Switch both days", on_click=lambda: relocate(do.switch)).props("outline"), "switch-go")
            if day >= v.today:
                ui.separator()
                with ui.row().classes("gap-2"):
                    if s.kind != "rest":
                        extra = slot.startswith("extra")
                        tid(ui.button("Delete" if extra else "Skip", icon="delete" if extra else "event_busy",
                                      on_click=lambda: self.do(do.skip, day, slot, dialog=d)).props("outline color=negative"), "skip-go")
                    if s.chosen and not slot.startswith("extra"):
                        tid(ui.button("Back to the plan", icon="undo", on_click=lambda: self.do(do.swap, day, "original", slot, dialog=d)).props("outline"), "original-go")

    # ---------- calendar ----------

    def draw_calendar(self):
        """The Intervals.icu calendar, drawn from its data: its own pages do not stay signed in inside another page."""
        today = self.v.today
        self.cal_day, self.cal_mode = getattr(self, "cal_day", today), getattr(self, "cal_mode", "Day")
        month = self.cal_mode == "Month"

        def go(day, mode=None):
            self.cal_day, self.cal_mode = day, mode or self.cal_mode
            self.draw()

        def step(n):
            if not month:
                return go(self.cal_day + timedelta(n))
            first = self.cal_day.replace(day=1)
            go((first - timedelta(1)).replace(day=1) if n < 0 else (first + timedelta(32)).replace(day=1))
        with ui.row().classes("w-full items-center gap-2 mb-3"):
            tid(ui.toggle(["Day", "Month"], value=self.cal_mode, on_change=lambda e: go(self.cal_day, e.value)).props("no-caps"), "cal-mode")
            tid(ui.button("Today", on_click=lambda: go(today)).props("outline"), "cal-today")
            tid(ui.button(icon="chevron_left", on_click=lambda: step(-1)).props('flat round aria-label="Earlier"'), "cal-back")
            tid(ui.button(icon="chevron_right", on_click=lambda: step(1)).props('flat round aria-label="Later"'), "cal-next")
            tid(ui.label(f"{self.cal_day:%B %Y}" if month else nice(self.cal_day) + (" (today)" if self.cal_day == today else "")).classes("text-lg font-medium"), "cal-title")
            ui.link("Open Intervals.icu", "https://intervals.icu/", new_tab=True).classes("ml-auto")
        first = last = self.cal_day
        if month:
            first = first.replace(day=1)
            last = (first + timedelta(32)).replace(day=1) - timedelta(1)
            first, last = first - timedelta(first.weekday()), last + timedelta(6 - last.weekday())
        box = ui.element("div").classes("w-full")
        with box:
            ui.spinner()

        async def fill():
            try:
                c, problem = await run.io_bound(service.calendar, self.athlete, first, last), None
            except Exception as e:
                c, problem = None, str(e)
            if box.is_deleted:
                return
            box.clear()
            with box:
                if problem:
                    ui.label(f"Could not load the calendar: {problem}")
                elif month:
                    self.draw_month(c, first, last, today, go)
                else:
                    self.draw_calendar_day(c)
        ui.timer(0, fill, once=True)

    def draw_month(self, c, first, last, today, go):
        with ui.element("div").classes("month"):
            for n in range(7):
                ui.label(f"{first + timedelta(n):%a}").classes("weekday muted")
            for n in range((last - first).days + 1):
                day = first + timedelta(n)
                done = [a for a in c.done if a.day == day]
                planned = [e for e in c.planned if e.day == day and not e.done]
                kind = "cell" + (" now" if day == today else "") + (" other" if day.month != self.cal_day.month else "")
                with tid(ui.element("div").classes(kind + ("" if done or planned or day == today else " empty")), f"cal-{day}").on("click", lambda day=day: go(day, "Day")):
                    ui.html(f"<b class='when'><span class='far'>{day:%a} </span>{day.day}</b>", sanitize=False)
                    for a in done:
                        ui.label(a.name + (f", {a.miles:g} mi" if a.miles else "") + (f", load {a.load:.0f}" if a.load else "")).classes("item done")
                    for e in planned:
                        ui.label(e.name).classes("item")

    def draw_calendar_day(self, c):
        if not c.done and not c.planned:
            ui.label("Nothing on this day").classes("muted")
        with ui.element("div").classes("days"):
            for a in c.done:
                with tid(ui.element("div").classes("day"), f"cal-done-{a.id}"):
                    ui.label(a.name).classes("font-medium")
                    ui.label(f"Started {a.at}").classes("muted")
                    self.draw_done(a)
            for e in c.planned:
                with tid(ui.element("div").classes("day"), f"cal-planned-{e.id}"):
                    ui.label(e.name).classes("font-medium")
                    facts = [f"{e.minutes} min"] if e.minutes else []
                    facts += [f"{e.miles:g} mi"] if e.miles else []
                    facts += [f"load {e.load}"] if e.load else []
                    ui.label(("Planned, completed" if e.done else "Planned") + (": " if facts else "") + ", ".join(facts)).classes("muted")
                    if e.description:
                        ui.label(e.description).classes("words mt-2")

    # ---------- gym ----------

    def draw_gym(self):
        v, store = self.v, self.store
        self.gym_day = getattr(self, "gym_day", None) or v.today
        days = [v.today - timedelta(n) for n in range(14)]
        if self.gym_day not in days:
            self.gym_day = v.today
        day = self.gym_day
        planned = next((s for s in v.sessions if s.day == day and s.kind.startswith("gym_")), None)
        kind = planned and planned.kind[4:]
        picked = store.get(f"session:{day}")
        guess = do.strength.kind_of([x.exercise for x in v.lift_log if x.date == day] or store.get(f"draft:{day}", {}))
        session = picked or kind or guess or "push"
        ui.label(f"Current block: {v.stage}. {v.stage_about}").classes("muted mb-2")
        with ui.row().classes("w-full items-end gap-4 mb-2"):
            def pick_day(e):
                self.gym_day = e.value
                self.draw()

            def pick_session(e):
                store[f"session:{day}"] = e.value
                self.draw()
            tid(ui.select({d: nice(d) + (" (today)" if d == v.today else "") for d in days}, value=day, label="Day",
                          on_change=pick_day).classes("w-44"), "gym-day")
            tid(ui.toggle(SESSION, value=session, on_change=pick_session).props("no-caps"), "gym-session")
        tid(ui.label(f"Goes with {planned.name}, planned for this day." if planned else
                     "No gym session is planned for this day. Log what you did: it is matched to this week's planned session of the same kind, "
                     "or added as an extra one.").classes("muted mb-3"), "gym-match")
        self.gym_box = ui.element("div").classes("w-full")
        with self.gym_box:
            ui.spinner()
        ui.timer(0, lambda: self.fill_gym(day, session, picked if not planned else None, self.gym_box), once=True)
        self.draw_lift_history()

    async def fill_gym(self, day, session, picked, box):
        # What is typed is kept per day, so a locked phone or a reload does not lose it.
        draft = self.store.setdefault(f"draft:{day}", {})
        try:
            form = await run.io_bound(service.read, self.athlete, do.gym_form, day, session, list(draft))
        except Exception as e:
            box.clear()
            with box:
                ui.label(f"Could not load the session: {e}")
            return
        if box is not self.gym_box or box.is_deleted:
            return                              # another day was picked meanwhile
        box.clear()
        with box, ui.element("div").classes("days"):
            for x in form:
                self.exercise(day, x, draft)
        shown = {x.exercise for x in form}
        names = {k: f"{x.label} ({x.group})" for k, x in sorted(self.v.lifts.items(), key=lambda i: (i[1].group != session, i[1].label)) if k not in shown}

        def add(e):
            if e.value:
                draft[e.value] = {"sets": [], "rpe": None}
                self.draw()
        with box:
            tid(ui.select(names, with_input=True, label="Add another exercise", on_change=add).props('clearable behavior=menu')
                .classes("w-full max-w-md mt-3"), "gym-add")
            with ui.element("div").classes("savebar"):
                tid(ui.button("Save", icon="save", on_click=lambda: self.save_gym(day, picked, draft)), "gym-save")

    def counter(self, name, label, value, step, start, top, change, hint=""):
        """A number with a minus and a plus button. The first press on an empty one fills in `start`."""
        def press(way):
            now = field.value
            field.set_value(start if now is None else min(top, max(0, now + way * step)))
        with ui.row().classes("items-center no-wrap gap-0"):
            tid(ui.button(icon="remove", on_click=lambda: press(-1)).props(f'flat round dense aria-label="Less {label}"'), name + "-less")
            field = tid(ui.number(value=value, min=0, max=top, placeholder=hint, on_change=lambda e: change(e.value))
                        .props(f'dense outlined hide-bottom-space inputmode="decimal" aria-label="{label}"').classes("count"), name)
            tid(ui.button(icon="add", on_click=lambda: press(1)).props(f'flat round dense aria-label="More {label}"'), name + "-plus")
        return field

    def exercise(self, day, x, draft):
        ex, old, last, goal = x.exercise, x.logged, x.last, x.goal
        unit = "seconds" if goal.hold else "reps"
        weight = goal.weight if goal.weight is not None else max((w for w, _ in last.pairs), default=None) if last else None
        blank = lambda: [(weight, None)] * goal.sets
        value = Draft(**draft[ex]) if draft.get(ex) else Draft(sets=old.pairs, rpe=old.rpe) if old else Draft(sets=blank())
        if not value.sets:                      # just added
            value = Draft(sets=old.pairs, rpe=old.rpe) if old else Draft(sets=blank())

        def keep():
            draft[ex] = value.model_dump()         # the browser's storage holds plain JSON
            compare.refresh()

        @ui.refreshable
        def compare():
            now = [(s.weight or 0, s.reps) for s in value.sets if s.reps]
            if not last:
                return ui.label("First time: nothing to compare with yet.").classes("muted")
            text = f"Last, {nice(last.date)}: {do.strength.did(ex, last.pairs)}" + (f" (RPE {last.rpe:g})" if last.rpe else "")
            ui.label(text).classes("muted")
            if now:
                tid(ui.label("Now: " + do.strength.change(ex, now, last.pairs)).classes("text-sm font-medium"), f"{ex}-change")

        @ui.refreshable
        def rows():
            with ui.row().classes("no-wrap gap-2 muted w-full"):
                ui.label("").classes("w-3")
                ui.label("lb" + (f", {goal.unit}" if goal.unit else "")).classes("grow basis-0 text-center")
                ui.label(unit).classes("grow basis-0 text-center")
            fields = []

            def put(number, key, i):
                one, before = value.sets[i], value.sets[i].weight
                setattr(one, key, number if number is None or key == "weight" else round(number))
                if key == "weight" and i + 1 < len(fields):          # the sets still to come follow
                    after = value.sets[i + 1]
                    if after.reps is None and after.weight == before:
                        fields[i + 1].set_value(number)
                keep()
            for i, one in enumerate(value.sets):
                with ui.row().classes("items-center justify-between no-wrap gap-1 w-full"):
                    ui.label(f"{i + 1}").classes("muted w-3")
                    fields.append(self.counter(f"{ex}-w{i}", f"weight, set {i + 1}", one.weight, goal.step, weight if weight is not None else goal.step, 1000,
                                 lambda n, i=i: put(n, "weight", i)))
                    self.counter(f"{ex}-r{i}", f"{unit}, set {i + 1}", one.reps, 5 if goal.hold else 1, goal.hi, 100, lambda n, i=i: put(n, "reps", i),
                                 hint=str(goal.hi))

        def more():
            value.sets.append(value.sets[-1].model_copy() if value.sets else DraftSet(weight=weight))
            keep()
            rows.refresh()

        def fewer():
            if len(value.sets) > 1:
                value.sets.pop()
                keep()
                rows.refresh()

        def as_planned():
            for s in value.sets:
                s.reps = s.reps or goal.hi
                s.weight = weight if s.weight is None else s.weight
            keep()
            rows.refresh()

        def leave_out():
            draft.pop(ex, None)
            self.draw()

        with tid(ui.element("div").classes("day"), f"ex-{ex}"):
            with ui.row().classes("w-full items-center justify-between no-wrap"):
                ui.label(x.label).classes("font-medium")
                if old:
                    tid(ui.button(icon="delete", on_click=lambda: self.drop_lift(day, ex, draft))
                        .props(f'flat round dense color=negative aria-label="Delete {x.label}"'), f"{ex}-delete")
                elif not x.planned:
                    tid(ui.button(icon="close", on_click=leave_out).props(f'flat round dense aria-label="Leave out {x.label}"'), f"{ex}-close")
            rest = x.text.partition(": ")[2]
            ui.label(rest[:1].upper() + rest[1:]).classes("muted")
            with ui.element("div").classes("mb-2"):
                compare()
            rows()
            with ui.row().classes("items-center gap-1 mt-1"):
                tid(ui.button(icon="remove", on_click=fewer).props('flat round dense aria-label="Remove a set"'), f"{ex}-fewer")
                ui.label("Sets").classes("muted")
                tid(ui.button(icon="add", on_click=more).props('flat round dense aria-label="Add a set"'), f"{ex}-more")
                if not old:
                    tid(ui.button("Did it all", icon="done_all", on_click=as_planned).props("flat dense"), f"{ex}-all")

                def effort(e):
                    value.rpe = e.value
                    keep()
                tid(ui.select({None: "Not noted", **{n: f"{n:g}" for n in (5, 6, 7, 7.5, 8, 8.5, 9, 9.5, 10)}}, value=value.rpe, label="RPE",
                              on_change=effort).props("dense").classes("w-28"), f"{ex}-rpe")

    async def drop_lift(self, day, ex, draft):
        draft.pop(ex, None)
        await self.do(do.delete_lift, day, ex)

    async def save_gym(self, day, session, draft):
        label = lambda ex: self.v.lifts[ex].label
        entries, before = {}, {x.exercise for x in self.v.lift_log if x.date == day}
        for ex, x in draft.items():
            x = Draft(**x)
            sets = [(s.weight, s.reps) for s in x.sets if s.reps]
            if any(weight is None for weight, _ in sets):
                return ui.notify(f"{label(ex)}: fill in the weight, or 0 for bodyweight", type="warning")
            if sets:
                try:
                    entries[ex] = do.entry(sets, x.rpe)
                except do.Refused as e:
                    return ui.notify(f"{label(ex)}: {e}", type="warning")
            elif ex in before and x.sets:
                return ui.notify(f"{label(ex)} has no reps now. To remove it, use its delete button.", type="warning")
        if not entries:
            return ui.notify("Nothing new to save. Fill in the reps you did.", type="warning")
        if await self.do(do.gym, day, entries, session):
            self.store.pop(f"draft:{day}", None)
            self.store.pop(f"session:{day}", None)
            self.draw()

    def draw_lift_history(self):
        log = self.v.lift_log
        if not log:
            return
        ui.label("Logged sessions").classes("text-lg font-medium mt-6")
        for day in sorted({x.date for x in log}, reverse=True)[:12]:
            with tid(ui.element("div").classes("day mt-2"), f"history-{day}"):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label(nice(day)).classes("font-medium")
                    tid(ui.button("Edit", on_click=lambda day=day: self.edit_day(day)).props("flat dense"), f"edit-{day}")
                for x in log:
                    if x.date == day:
                        past = max((y for y in log if y.exercise == x.exercise and y.date < day), key=lambda y: y.date, default=None)
                        ui.label(f"{self.v.lifts[x.exercise].label}: {do.strength.did(x.exercise, x.pairs)}" + (f" (RPE {x.rpe:g})" if x.rpe else "")
                                 + (f". {do.strength.change(x.exercise, x.pairs, past.pairs)}" if past else "")).classes("words")

    def edit_day(self, day):
        self.gym_day = day
        ui.run_javascript("window.scrollTo(0, 0)")
        self.draw()

    # ---------- log ----------

    def draw_log(self):
        v, today = self.v, self.v.today
        days = {today - timedelta(n): nice(today - timedelta(n)) + (" (today)" if n == 0 else "") for n in range(14)}
        with ui.element("div").classes("days"):
            with ui.element("div").classes("day"):
                ui.label("Unplanned sport").classes("text-lg font-medium")
                sport = tid(ui.input("Sport", placeholder="Tennis, hike, football").classes("w-full"), "log-sport")
                with ui.row().classes("w-full"):
                    minutes = tid(ui.number("Minutes", min=1, max=1440, precision=0).classes("w-24"), "log-minutes")
                    when = tid(ui.select(days, value=v.today, label="Day").classes("w-44"), "log-day")
                ui.label("How hard it felt, 1 to 10").classes("muted mt-2")
                rpe = tid(ui.slider(min=1, max=10, value=5, step=1).props("label-always markers snap").classes("px-2 mt-6"), "log-rpe")
                tracked = tid(ui.checkbox("Intervals.icu already shows a load for it"), "log-tracked")

                async def save():
                    if not (sport.value or "").strip() or not minutes.value:
                        return ui.notify("Fill in the sport and the minutes", type="warning")
                    await self.do(do.log, sport.value, int(minutes.value), int(rpe.value), when.value, tracked.value)
                tid(ui.button("Save", on_click=save).classes("block mt-2"), "log-go")
                for i, x in reversed(list(enumerate(v.impromptu))):
                    with ui.row().classes("session w-full items-center justify-between no-wrap mt-2"):
                        ui.label(f"{nice(x.date)}: {x.sport}, {x.minutes} min at {x.rpe}/10, load {x.load:.0f}")
                        tid(ui.button(icon="delete", on_click=lambda i=i, x=x: self.do(do.delete_log, i, x))
                            .props(f'flat round dense color=negative aria-label="Delete {html_safe(x.sport)}"'), f"log-delete-{i}")
            with ui.element("div").classes("day"):
                ui.label("Illness").classes("text-lg font-medium")
                ill = next((x for x in v.sick if not x.end), None)
                if ill:
                    ui.label(f"Ill since {nice(ill.start)}")
                    span = {k: t for k, t in days.items() if k >= ill.start}
                    last = tid(ui.select(span, value=v.today, label="Last day with symptoms").classes("w-full"), "well-day")
                    tid(ui.button("I am well again", on_click=lambda: self.do(do.well, last.value)).classes("mt-3"), "well-go")
                else:
                    start = tid(ui.select(days, value=v.today, label="First day of symptoms").classes("w-full"), "sick-start")
                    until = tid(ui.select({None: "Still ill", **days}, value=None, label="Last day").classes("w-full"), "sick-until")
                    fever = tid(ui.checkbox("Fever"), "sick-fever")
                    note = ui.input("Note").classes("w-full")
                    tid(ui.button("Save", on_click=lambda: self.do(do.sick, start.value, until.value, fever.value, note.value or "")).classes("mt-3"), "sick-go")
                for i, x in reversed(list(enumerate(v.sick))):
                    with ui.row().classes("session w-full items-center justify-between no-wrap mt-2"):
                        ui.label(f"{nice(x.start)} to {nice(x.end) if x.end else 'now'}" + (", fever" if x.fever else "") + (f": {x.note}" if x.note else ""))
                        tid(ui.button(icon="delete", on_click=lambda i=i, x=x: self.do(do.delete_sick, i, x))
                            .props('flat round dense color=negative aria-label="Delete illness"'), f"sick-delete-{i}")

    # ---------- season ----------

    def draw_season(self):
        box = ui.element("div").classes("w-full")
        with box:
            ui.spinner()

        async def fill():
            try:
                rows = await run.io_bound(service.read, self.athlete, do.weeks)
            except Exception as e:
                rows = None
                problem = str(e)
            if box.is_deleted:
                return
            box.clear()
            with box:
                if rows is None:
                    return ui.label(f"Could not load the season: {problem}")
                ui.label(SOURCE[self.v.source]).classes("muted mb-2")
                with tid(ui.column().classes("gap-1 mb-3"), "races"):
                    for r in self.v.races:
                        ui.label(f"{nice(r.day)}: {r.name} ({r.priority} race{', target ' + r.target if r.target else ''})").classes("font-medium")
                        ui.label(r.about).classes("muted")
                    if not self.v.races:
                        ui.label("No race ahead. Add races to your Intervals.icu calendar as A, B or C race, with a target time if you have one.").classes("muted")
                names = [("week", "Week of"), ("phase", "Phase"), ("target", "Target load"), ("planned", "Planned load"), ("run_miles", "Run mi"),
                         ("long_miles", "Longest run mi"), ("run_h", "Run h"), ("ride_h", "Ride h"), ("gym_h", "Gym h"), ("total_h", "Total h")]
                tid(ui.table(columns=[{"name": k, "label": t, "field": k, "align": "left" if k in ("week", "phase") else "right"} for k, t in names],
                             rows=[{**r.model_dump(), "week": nice(r.week), "phase": r.phase + (", recovery" if r.recovery else "")} for r in rows],
                             row_key="week", pagination=0).props("flat dense hide-bottom").classes("w-full"), "season")
        ui.timer(0, fill, once=True)


    # ---------- settings ----------

    def draw_settings(self):
        """The sign-up form; later the place to change the answers."""
        v, s = self.v, self.v.settings
        head = lambda text: ui.label(text).classes("text-lg font-medium")
        hint = lambda text: ui.label(text).classes("muted")
        hours = lambda label, value, name, least=0: tid(ui.number(label, value=value, min=least, max=25, step=0.5).classes("w-32"), name)
        if not v.signed_up:
            ui.label("Set up your plan").classes("text-xl font-medium")
            ui.label("Your plan is built from these answers, your Intervals.icu targets if you have any, and what you recorded there. "
                     "Nothing goes on your calendar until you press Upload.").classes("mb-3")
        with ui.element("div").classes("days"):
            with ui.element("div").classes("day"):
                head("You")
                city = CityPicker(s.city)
                goal = tid(ui.select(do.GOALS, value=s.goal, label="Goal").classes("w-full"), "set-goal")
                race = tid(ui.input("Race day, if you have one", value=str(s.race_day or "")).props("type=date stack-label").classes("w-full"), "set-race")
                race.bind_visibility_from(goal, "value", lambda g: g not in (None, "fitness"))
                hint("A normal week now, in hours. 0 leaves the sport out.").classes("mt-3")
                with ui.row():
                    run = hours("Running", s.run_hours, "set-run")
                    ride = hours("Riding", s.ride_hours, "set-ride")
            with ui.element("div").classes("day"):
                head("Time and gym")
                with ui.row():
                    start = hours("Hours a week now", s.start_hours, "set-start", 2)
                    most = hours("At most, later", s.max_hours, "set-max", 2)
                hint("Everything together, gym included.")
                gym = {k: tid(ui.checkbox(t, value=k in s.gym), f"set-gym-{k}") for k, t in SESSION.items()}
                lifts = {}
                hint("A recent hard set, if you know one. It sets your first weights.").classes("mt-3")
                for k, label in do.strength.MAIN.items():
                    with ui.row().classes("items-center no-wrap gap-2"):
                        ui.label(label + (f" (max about {s.lifts[k]:g})" if s.lifts.get(k) else "")).classes("w-32")
                        lifts[k] = [tid(ui.number(u, min=low, max=high).props("dense").classes("w-20"), f"set-{k}-{u}") for u, low, high in (("lb", 5, 1000), ("reps", 1, 20))]
            with ui.element("div").classes("day"):
                head("Injuries")
                hint("What should the plan leave out for now?")
                avoid = {k: tid(ui.checkbox(t, value=k in s.avoid), f"set-avoid-{k}") for k, t in do.AVOID.items()}
                injuries = tid(ui.textarea("Note to yourself", value=s.injuries).props("autogrow maxlength=500").classes("w-full"), "set-injuries")
                hint("Only the boxes change the plan, not the note. With pain, or a condition that limits exercise, ask a doctor first.")
            with ui.element("div").classes("day"):
                head("Which day for what")
                days = {k: tid(ui.select(WEEKDAYS, value=getattr(s.days, k), label=t).props("dense").classes("w-full"), f"set-{k}") for k, t in do.DAY_OF.items()}

        async def save():
            if not start.value or not most.value:
                return ui.notify("Fill in your hours a week", type="warning")
            if any((a.value is None) != (b.value is None) for a, b in lifts.values()):
                return ui.notify("Give both the weight and the reps of a lift, or neither", type="warning")
            more = {"goal": goal.value, "race_day": race.value or None, "run_hours": run.value, "ride_hours": ride.value,
                                   "lifts": {k: {"weight": a.value, "reps": b.value} for k, (a, b) in lifts.items() if a.value}}
            try:
                form = do.checked(SignUp, days={k: x.value for k, x in days.items()}, gym=[k for k, x in gym.items() if x.value],
                                  start_hours=start.value, max_hours=most.value, city=city.picked,
                                  avoid=[k for k, x in avoid.items() if x.value], injuries=injuries.value or "", **more)
            except do.Refused as e:
                return ui.notify(str(e), type="warning", multi_line=True, timeout=7000)
            new = not v.signed_up
            if await self.do(do.settings, form) and new:
                self.tabs.set_value("Plan")      # to look it over and upload it
        tid(ui.button("Save" if v.signed_up else "Create my plan", icon="save", on_click=save).classes("mt-3"), "set-go")
        if v.signed_up:
            self.draw_health()
            said, bad = advisories.summary()
            if said:
                tid(ui.label(said).classes("mt-3 text-sm " + ("text-negative" if bad else "muted")), "software-check")

    def draw_health(self):
        v, web = self.v, load_config().web
        url = health.address(web, self.origin)
        rows = lambda some: "\n".join(f"- `{k}`: **{name}**" + ("" if f == RECENT else f" ({f.removeprefix(RECENT + '; ')})") for k, name, f in some)

        async def make():
            if v.health_key and not await self.ask("Make a new key? The one in your Shortcut stops working.", "New key"):
                return
            key = await run.io_bound(health.new_key, self.athlete)
            with self.host, ui.dialog().props("persistent") as d, ui.card():
                ui.label("Put this key in your Shortcut. It is shown only now. It can only send Health data, but that can change your plan, so do not share it or a copy of the Shortcut.").classes("words")
                tid(ui.input("Key", value=key).props("readonly").classes("w-full"), "health-key")
                with ui.row().classes("w-full justify-end"):
                    ui.button("Copy", icon="content_copy", on_click=lambda: ui.clipboard.write(key)).props("flat")
                    tid(ui.button("Done", on_click=lambda: d.submit(True)), "health-key-done")
            await d
            d.delete()
            await self.load()

        async def forget():
            if await self.ask("Remove the key and delete all Apple Health data stored here? What is in your Health app stays.", "Delete"):
                await run.io_bound(health.forget, self.athlete)
                await self.load()
        with tid(ui.element("div").classes("day mt-4"), "set-health"):
            ui.label("Apple Health").classes("text-lg font-medium")
            ui.label("A Shortcut on your iPhone can send sleep, HRV, resting heart rate and more. HRV and resting heart rate count when a rest day "
                     "is decided, after about two weeks of data. It stays on this planner's computer.").classes("muted")
            ui.label(f"Last received {v.health_at}." if v.health_at else "Waiting for the first data." if v.health_key else "Not set up.").classes("my-2")
            with ui.row():
                tid(ui.button("New key" if v.health_key else "Create key", icon="key", on_click=make).props("outline"), "health-new")
                if v.health_key or v.health_at:
                    tid(ui.button("Remove", icon="delete", on_click=forget).props("flat color=negative"), "health-forget")
            if v.syncs:
                with tid(ui.expansion("Recent syncs", icon="history").classes("w-full"), "health-syncs"):
                    ui.label("Each time your key was used, and from which network address. If one was not you, make a new key.").classes("muted")
                    for x in reversed(v.syncs):
                        ui.label(f"{x.at} from {x.sender}, {x.times} sent that day" + ("" if x.saved else ", nothing saved")).classes("text-sm")
            for kind, problem in v.health_problems.items():
                ui.label(f"{kind}: {problem}").classes("text-negative text-sm")
            with tid(ui.expansion("Set it up with the finished Shortcut", icon="download").classes("w-full"), "health-ready"):
                ui.markdown(READY.format(name=SHORTCUT, one_source=ONE_SOURCE))
                tid(ui.link("Download the Shortcut", "/planner-health.shortcut"), "health-file")
            with tid(ui.expansion("Notice travel and jet lag", icon="flight").classes("w-full"), "health-location"):
                if v.phone:
                    spot = f", near {v.phone.lat:g}, {v.phone.lon:g}" if v.phone.lat is not None else ", no location yet"
                    ui.label(f"Your phone was last seen on {nice(v.phone.day)}, UTC{v.phone.offset / 60:+g}{spot}.")
                ui.markdown(LOCATION.format(name=SHORTCUT, url=url))
            with tid(ui.expansion("Or build the Shortcut by hand", icon="phone_iphone").classes("w-full"), "health-guide"):
                ui.markdown(GUIDE.format(name=SHORTCUT, recent=RECENT, url=url, first=rows(HEALTH), more=rows(MORE_HEALTH), one_source=ONE_SOURCE))


class CityPicker:
    """A field that suggests places from the weather service while you type. Only a suggestion can be chosen."""

    def __init__(self, city):
        self.city, self.places, self.typed, self.picked = city, {}, "", None
        self.field = tid(ui.select([city] if city else [], value=city, with_input=True, label="City or postcode, for the weather",
                                   on_change=self.choose).props("input-debounce=300 behavior=menu").classes("w-full"), "set-city")
        self.field.on("input-value", self.suggest, throttle=0.3, leading_events=False)
        self.field.on("blur", self.restore)
        self.note = tid(ui.label("Type a few letters, then pick from the list.").classes("muted"), "set-city-note")

    async def suggest(self, e):
        text = self.typed = (e.args or "").strip()
        if len(text) < 2 or text == self.field.value:
            return
        try:
            found = await run.io_bound(weather.search, text)
        except Exception:
            self.note.text = "The weather service did not answer. Try again in a moment."
            return
        if text != self.typed:               # an answer to older letters
            return
        self.places = {p.name: p for p in found}
        self.note.text = "Pick your city from the list." if found else f"No place found for {text}."
        self.field.set_options(list(self.places))

    def choose(self, e):
        if e.value in self.places:
            self.picked, self.typed = self.places[e.value], e.value
            self.note.text = "Press Save below to use this city."

    def restore(self):
        """Left without picking: show the last choice again."""
        last = self.picked.name if self.picked else self.city
        if last and self.field.value != last:
            self.field.set_options([last], value=last)


def html_safe(text):
    return "".join(c for c in text if c.isalnum() or c == " ")


def register():
    @ui.page("/")
    def home(request: Request):
        Page(request.session["athlete"], str(request.base_url).rstrip("/")).build()
