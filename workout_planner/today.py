"""The Today page: draws what dashboard.build() worked out. Rings and bars are plain SVG and HTML, charts are ECharts."""
from datetime import timedelta
from html import escape
from math import cos, pi, sin
from urllib.parse import quote

from nicegui import ui

from . import actions as do
from . import dashboard, progress, recovery, shortcut

INK, SOFT, GRID, CARD = "#E6EAF2", "#94A3B8", "#232A38", "#151A23"
STATUS = {"good": "#10B981", "warn": "#F59E0B", "bad": "#EF4444", "fresh": "#3B82F6", "info": "#0891B2", "idle": "#64748B"}
# One colour per measure wherever it is drawn. Neighbours were checked for colour blindness on the card colour.
FITNESS, FATIGUE, HRV, HEART, RUN, RIDE = "#0891B2", "#8B5CF6", "#EC4899", "#CBD5E1", "#3987E5", "#D95926"
STAGES = (("deep", "Deep", "#5B54EA"), ("core", "Core", "#818CF8"), ("rem", "REM", "#C7D2FE"), ("awake", "Awake", "#64748B"))
ZONES = (("Fresh", "fresh", 5, 25), ("Grey zone", "idle", -5, 5), ("Optimal training", "good", -30, -5), ("High risk", "bad", None, -30))

CSS = """
body.body--dark,.body--dark .q-page-container{background:#0B0E14;color:#E6EAF2}
.body--dark .q-header{background:#0B0E14!important;border-bottom:1px solid #232A38}
.body--dark .q-card,.body--dark .q-menu,.body--dark .q-table__card{background:#151A23}
.body--dark .day,.body--dark .cell{background:#151A23;border-color:#232A38}
.body--dark .day.now,.body--dark .cell.now{border-color:#2BB08F}
.body--dark .q-tab--active{color:#2BB08F}
.dash{display:grid;gap:12px;width:100%;grid-template-columns:minmax(0,1fr)}
.dash .q-btn-toggle .q-btn{padding:2px 10px}
.tile{background:#151A23;border:1px solid #232A38;border-radius:16px;padding:16px;min-width:0}
.tile h2{font-size:14px;font-weight:600;line-height:1.3;margin:0}
.soft{color:#94A3B8;font-size:12px;line-height:1.4}
.rings{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.gauge{height:100%;text-align:center;display:flex;flex-direction:column;align-items:center;gap:4px}
.gauge svg{width:100%;max-width:168px;height:auto}
.gauge .arc{transition:stroke-dashoffset .8s ease}
.state{display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:600;line-height:1.3}
.state::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--c);flex:none}
.dials{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.dial{display:flex;align-items:center;gap:14px}.dial svg{width:76px;flex:none;height:auto}.dial>div{min-width:0}
.head{font-size:16px;font-weight:600;margin:12px 0 0;line-height:1.3}
.sports{display:grid;grid-template-columns:repeat(var(--n),minmax(0,1fr));grid-template-rows:auto auto;grid-auto-flow:column;gap:12px}
.meter{display:flex;gap:20px;align-items:center;margin:8px 0 4px}.meter svg{width:190px;max-width:46%;flex:none;height:auto}
.facts{display:grid;gap:6px;font-size:13px;min-width:0}.facts b{font-weight:600}.facts .soft{display:block}
.road{position:relative;height:10px;border-radius:5px;background:#232A38;margin:34px 0 30px}.road i{position:absolute;top:0;height:10px;border-radius:5px}
.road span{position:absolute;transform:translateX(-50%);font-size:12px;white-space:nowrap}.road em{position:absolute;top:-5px;width:3px;height:20px;border-radius:2px;transform:translateX(-50%)}
.vitals{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.more{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.big{font-size:28px;font-weight:600;line-height:1.1}.big small{font-size:13px;font-weight:400;color:#94A3B8}
.stages{display:flex;gap:2px;height:14px;width:100%}.stages i{border-radius:4px;min-width:2px}
.keys{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:#94A3B8}
.keys span::before{content:"";display:inline-block;width:10px;height:10px;border-radius:3px;background:var(--c);margin-right:6px;vertical-align:-1px}
.pill{display:flex;gap:10px;align-items:center;border:1px solid #EF444466;background:#EF44441A;border-radius:999px;padding:8px 16px;font-size:14px;line-height:1.35}
@media(max-width:1000px){.vitals,.dials{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:800px){.more,.sports{grid-template-columns:minmax(0,1fr)}.sports{grid-auto-flow:row}}
@media(max-width:480px){.q-tab{padding:0 2px!important;flex:1 1 0;min-width:0}.q-tab__label{font-size:11px}.q-tab__icon{font-size:20px}.rings,.vitals,.dials{gap:8px}.dial{flex-direction:column;text-align:center;gap:4px}.dial .state{text-align:left}.meter{gap:12px}.gauge,.tile{padding:12px 10px}.pill{border-radius:16px}}
@media(prefers-reduced-motion:reduce){.gauge .arc{transition:none}}
"""
# Rows without a value are left out; "Form zone" bands and the like never get a row.
TIP = """p => { const r = p.filter(x => x.value != null && x.value !== '-'); if (!r.length) return '';
  return '<b>' + r[0].axisValueLabel + '</b>' + r.map(x => '<br>' + x.marker + x.seriesName + ' <b>' + Math.round(x.value * 10) / 10 + '</b>').join('') }"""
HOURS = """p => { const r = p.filter(x => x.value != null); if (!r.length) return ''; const t = m => Math.floor(m / 60) + ' h ' + Math.round(m % 60) + ' min';
  return '<b>' + r[0].axisValueLabel + '</b>' + r.map(x => '<br>' + x.marker + x.seriesName + ' <b>' + t(x.value * 60) + '</b>').join('') }"""


CLOCK = "v => Math.floor(v / 60) + ':' + String(Math.round(v % 60)).padStart(2, '0')"
PACE = "p => '<b>' + p[0].axisValueLabel + '</b><br>' + p[0].marker + p[0].seriesName + ' <b>' + (" + CLOCK + ")(p[0].value) + ' per mile</b>'"
DAY = "v => new Date(v).toLocaleDateString('en-US', {month: 'short', day: 'numeric'})"
DOT = "p => p.value[2]"


def short(d):
    return f"{d:%b} {d.day}"


def hm(minutes):
    return f"{minutes // 60:.0f} h {minutes % 60:.0f} min" if minutes >= 60 else f"{minutes:.0f} min"


def rounded(values, digits=1):
    return [None if v is None else round(v, digits) for v in values]


# ---------- pieces ----------

def html(text):
    return ui.html(text, sanitize=False)          # only our own words and numbers go in


def keys(pairs):
    html('<div class="keys">' + "".join(f'<span style="--c:{c}">{t}</span>' for t, c in pairs) + "</div>").classes("w-full")


def ring(title, r, name):
    around = 2 * pi * 52
    html(f'''<div class="tile gauge" data-testid="ring-{name}"><h2>{title}</h2>
<svg viewBox="0 0 120 120" role="img" aria-label="{title} {r.value}, {r.word}">
<circle cx="60" cy="60" r="52" fill="none" stroke="{GRID}" stroke-width="9"/>
<circle class="arc" cx="60" cy="60" r="52" fill="none" stroke="{STATUS[r.state]}" stroke-width="9" stroke-linecap="round" transform="rotate(-90 60 60)"
 stroke-dasharray="{around:.1f}" stroke-dashoffset="{around * (1 - r.share):.1f}" opacity="{1 if r.share else 0}"/>
<text x="60" y="61" text-anchor="middle" dominant-baseline="middle" fill="{INK}" font-size="30" font-weight="600">{r.value}</text></svg>
<span class="state" style="--c:{STATUS[r.state]}">{r.word}</span><span class="soft">{r.note}</span></div>''')


def base(days, *, tip=TIP, **more):
    return {"textStyle": {"fontFamily": "inherit"}, "animationDuration": 400, "aria": {"enabled": True},
            "grid": {"left": 8, "right": 8, "top": 16, "bottom": 4, "containLabel": True},
            "tooltip": {"trigger": "axis", "confine": True, "backgroundColor": "#0B0E14", "borderColor": GRID, "textStyle": {"color": INK, "fontSize": 12}, ":formatter": tip},
            "xAxis": {"type": "category", "data": days, "axisTick": {"show": False}, "axisLine": {"lineStyle": {"color": GRID}},
                      "axisLabel": {"color": SOFT, "fontSize": 11, "hideOverlap": True}},
            "yAxis": axis(), **more}


def axis(name=None, **more):
    return {"type": "value", "axisLabel": {"color": SOFT, "fontSize": 11}, "splitLine": {"lineStyle": {"color": GRID}},
            **({"name": name, "nameTextStyle": {"color": SOFT, "fontSize": 11}} if name else {}), **more}


def line(name, color, data, **more):
    style = {"width": 2, "color": color, **more.pop("lineStyle", {})}
    return {"name": name, "type": "line", "data": data, "showSymbol": False, "symbol": "circle", "symbolSize": 8, "itemStyle": {"color": color},
            "lineStyle": style, **more}


def bar(name, color, data, **more):
    return {"name": name, "type": "bar", "data": data, "barMaxWidth": 20, "itemStyle": {"color": color, "borderRadius": [4, 4, 0, 0]}, **more}


def mark(at, text, axis_="yAxis"):
    return {"silent": True, "symbol": "none", "lineStyle": {"color": SOFT, "width": 1.5, "type": [6, 4]},
            "label": {"formatter": text, "color": SOFT, "fontSize": 11, "position": "insideEndTop" if axis_ == "yAxis" else "end"}, "data": [{axis_: at}]}


def spark(values, color, middle=None):
    """A bare line: the tile beside it says the value."""
    known = [v for v in values if v is not None]
    if len(known) < 2:
        return
    low, high = min([*known, *([middle] if middle else [])]), max([*known, *([middle] if middle else [])])
    pad = (high - low or 1) * 0.15
    o = base(list(range(len(values))), grid={"left": 4, "right": 4, "top": 4, "bottom": 4}, tooltip={"show": False})
    o["xAxis"]["show"], o["yAxis"] = False, {"type": "value", "show": False, "min": low - pad, "max": high + pad}
    o["series"] = [line("", color, values, connectNulls=True, silent=True)]
    if middle:
        o["series"][0]["markLine"] = {**mark(middle, ""), "label": {"show": False}}
    ui.echart(o).classes("w-full").style("height:44px")


def chart(options, height, name):
    return ui.echart(options).classes("w-full").style(f"height:{height}px").props(f'data-testid="chart-{name}"')


# ---------- tiers ----------

def trend(d, span):
    """Fitness, fatigue and form on the left axis, HRV on the right one; after today, what the plan leads to."""
    past, ahead = d.days[-span:], d.ahead[:14]
    days = [short(x.day) for x in past + ahead]
    gap = [None] * len(past)
    joined = lambda field: [*gap[:-1], *rounded([getattr(x, field) for x in [past[-1], *ahead]])] if ahead else []
    form = [x.form for x in past + ahead if x.form is not None]
    low = min([-35, *form])
    fitness, fatigue, shape = ([*rounded([getattr(x, f) for x in past]), *[None] * len(ahead)] for f in ("fitness", "fatigue", "form"))
    hrv = rounded([x.hrv_week for x in past]) + [None] * len(ahead)
    o = base(days)
    o["grid"]["top"] = 32
    floor = int(low // 10 * 10)
    o["yAxis"] = [axis("Load", min=floor), axis("HRV ms", scale=True, splitLine={"show": False}, show=any(v is not None for v in hrv))]
    o["series"] = [
        line("Form", SOFT, shape, areaStyle={"color": SOFT, "opacity": 0.18}, lineStyle={"width": 1.5}, markArea={"silent": True, "data": [
            [{"yAxis": floor if a is None else a, "itemStyle": {"color": STATUS[s], "opacity": 0.08}}, {"yAxis": b}] for _, s, a, b in ZONES]}),
        line("Fitness", FITNESS, fitness), line("Fatigue", FATIGUE, fatigue, lineStyle={"type": "dashed"}),
        line("HRV, 7-day average", HRV, hrv, yAxisIndex=1, showSymbol=sum(v is not None for v in hrv) < 15, symbolSize=6, connectNulls=True)]
    if ahead:
        o["series"] += [line(n + " if you follow the plan", c, joined(f), lineStyle={"type": "dotted", "opacity": 0.8}) for n, c, f in
                        (("Fitness", FITNESS, "fitness"), ("Fatigue", FATIGUE, "fatigue"), ("Form", SOFT, "form"))]
        o["series"][1]["markLine"] = mark(short(past[-1].day), "Today", "xAxis")
    return o


def draw_trend(page, d):
    with ui.element("section").classes("tile"):
        with ui.row().classes("w-full items-center justify-between gap-2 mb-2"):
            html("<h2>Fitness, fatigue, form and HRV</h2>")
            pick = ui.toggle({30: "30 days", 60: "60", 90: "90"}, value=page.span).props('no-caps dense unelevated data-testid="span"')
        if all(x.fitness is None for x in d.days):
            return ui.label("Intervals.icu has no fitness for you yet. It appears after your first activities there.").classes("soft")
        keys([("Fitness", FITNESS), ("Fatigue (dashed)", FATIGUE), ("Form", SOFT), ("HRV, 7-day average", HRV)])
        c = chart(trend(d, page.span), 340, "trend")
        html('<div class="soft" style="margin:6px 0 4px">Background bands are the form zones, read on the left axis. They apply to the Form line only. Dotted lines show where the plan leads.</div>')
        keys([(n, STATUS[s]) for n, s, _, _ in ZONES])

        def change(e):
            page.span = e.value
            c.options.clear()
            c.options.update(trend(d, e.value))
            c.update()
        pick.on_value_change(change)


def tile(title, v, name, values, color, digits=0, sign=""):
    with ui.element("section").classes("tile flex flex-col gap-1").props(f'data-testid="vital-{name}"'):
        value = "–" if v.value is None else f"{v.value:{sign}.{digits}f}"
        html(f'<h2>{title}</h2><div class="big">{value} <small>{v.unit if v.value is not None else ""}</small></div>')
        html(f'<span class="state" style="--c:{STATUS[v.state]}">{v.word}</span>')
        if v.day and v.day != values[-1][0]:
            ui.label(f"Last reading {short(v.day)}").classes("soft")
        spark([x for _, x in values], color, v.base)


def draw_feel(page):
    v = page.v
    rows = [("This morning", v.feel, False, "feel")]
    if v.evening_day:
        rows.append(("Tonight" if v.evening_day == v.today else "Last night", v.evening, True, "feel-evening"))
        if v.evening_day < v.today:
            rows.reverse()
    with ui.element("section").classes("tile flex flex-col gap-2").props('data-testid="check-in"'):
        html("<h2>How do you feel?</h2>")
        with ui.element("div").classes("flex flex-row flex-wrap gap-x-8 gap-y-2"):
            for label, value, evening, name in rows:
                with ui.row().classes("items-center gap-x-3 gap-y-1"):
                    ui.label(label).classes("soft").style("min-width:76px")
                    ui.toggle({k: k.capitalize() for k in recovery.FEEL}, value=value, on_change=lambda e, evening=evening: page.do(do.feel, e.value, evening)).props(
                        f'no-caps dense unelevated data-testid="{name}"')
        about = ["Signs of fatigue: " + ", ".join(v.signals) + "." if v.signals else "No signs of fatigue."] + [v.feel_about] * bool(v.feel_about)
        about += [] if v.evening_day else ["The evening check-in opens at 5 pm."]
        ui.label(" ".join(about)).classes("soft")


def arc(value, unit, share, color, tick=None, size=34):
    """Half a dial. tick: where the goal sits on it."""
    around = pi * 80
    spot = ""
    if tick is not None:
        a = pi * (1 - tick)
        x, y = cos(a), -sin(a)
        spot = f'<line x1="{100 + 70 * x:.1f}" y1="{96 + 70 * y:.1f}" x2="{100 + 92 * x:.1f}" y2="{96 + 92 * y:.1f}" stroke="{INK}" stroke-width="3" stroke-linecap="round"/>'
    half = "M20 96 A80 80 0 0 1 180 96"
    return f'''<svg viewBox="0 0 200 112" role="img" aria-label="{value} {unit}"><path d="{half}" fill="none" stroke="{GRID}" stroke-width="12" stroke-linecap="round"/>
<path class="arc" d="{half}" fill="none" stroke="{color}" stroke-width="12" stroke-linecap="round" stroke-dasharray="{around:.1f}" stroke-dashoffset="{around * (1 - share):.1f}" opacity="{1 if share else 0}"/>{spot}
<text x="100" y="82" text-anchor="middle" fill="{INK}" font-size="{size}" font-weight="600">{value}</text><text x="100" y="104" text-anchor="middle" fill="{SOFT}" font-size="13">{unit}</text></svg>'''


def draw_dials(d):
    with ui.element("div").classes("dials"):
        for x in d.dials:
            name = x.title.lower().replace(" ", "-")
            html(f'''<div class="tile dial" data-testid="dial-{name}" style="height:100%">{arc(x.value, "", x.share, STATUS[x.state], size=56)}
<div><h2>{x.title}</h2><span class="state" style="--c:{STATUS[x.state]}">{x.word}</span><div class="soft">{x.note}</div></div></div>''')


# ---------- progress ----------

def clock(seconds):
    s = round(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def pace(speed):
    return clock(progress.MILE / speed)


def draw_race(r):
    """Where the race would end today, on a line from the fastest to the slowest likely time."""
    spots = [r.best, r.worst, *([r.target] if r.target else [])]
    low, high = min(spots), max(spots)
    edge = (high - low) * 0.12
    at = lambda x: 100 * (high + edge - x) / (high - low + 2 * edge)          # faster is further right
    with ui.element("section").classes("tile").props('data-testid="race"'):
        html(f'''<h2>{escape(r.name)}</h2><div class="soft">{r.day:%B} {r.day.day}, in {r.days} days</div>
<div style="display:flex;flex-wrap:wrap;gap:4px 24px;align-items:baseline;margin-top:8px"><div class="big">{clock(r.likely)} <small>if you raced today</small></div>
<span class="state" style="--c:{STATUS[r.state]}">{r.word}</span></div>
<div class="road"><i style="left:{at(r.worst):.1f}%;right:{100 - at(r.best):.1f}%;background:{RUN}88"></i><em style="left:{at(r.likely):.1f}%;background:{INK}"></em>
<span class="soft" style="left:{at(r.worst):.1f}%;top:16px">{clock(r.worst)}</span><span class="soft" style="left:{at(r.best):.1f}%;top:16px">{clock(r.best)}</span>''' + (
            f'<em style="left:{at(r.target):.1f}%;background:{STATUS["good"]}"></em><span style="left:{at(r.target):.1f}%;top:-26px">Target {clock(r.target)}</span>' if r.target else "") + "</div>")
        need = f" The target needs a threshold pace of about {pace(r.need)} per mile." if r.need else ""
        ui.label(f"Estimated from your threshold pace and what recreational runners hold for this distance. It assumes the long runs are done.{need}").classes("soft")


def months(points):
    """Labels for a line over a year."""
    return [short(p.day) for p in points]


def draw_threshold(s, run):
    color, name, unit = (RUN, "Threshold pace", "min per mile") if run else (RIDE, "Cycling eFTP", "W")
    show = pace if run else lambda x: f"{x:.0f}"
    with ui.element("section").classes("tile").props(f'data-testid="threshold-{"run" if run else "ride"}"'):
        html(f"<h2>{name}</h2>")
        if not s.now:
            return ui.label("No estimate yet. It needs a few hard efforts of 3 to 30 minutes.").classes("soft")
        top = max(s.best, s.goal or 0, s.setting or 0)
        low = s.low - 0.15 * (top - s.low or 0.1 * top)
        share = lambda x: max(0.02, min(1, (x - low) / (top - low)))
        mark_at = s.goal or s.setting
        by = "" if s.before is None else f"{abs(progress.MILE / s.now - progress.MILE / s.before):.0f} s per mile {'faster' if s.now >= s.before else 'slower'} than 3 months ago" if run else f"{s.now - s.before:+.0f} W against 3 months ago"
        facts = [f'<div><b>{show(s.best)}</b> <span class="soft" style="display:inline">best in a year</span></div>']
        facts += [f'<div><b>{show(s.goal)}</b> <span class="soft" style="display:inline">for your race target (white mark)</span></div>'] if s.goal else []
        facts += [f'<div><b>{show(s.setting)}</b> <span class="soft" style="display:inline">your zones use this{"" if s.goal else " (white mark)"}</span></div>'] if s.setting else []
        html(f'''<div class="meter">{arc(show(s.now), unit, share(s.now), color, share(mark_at) if mark_at else None)}
<div class="facts"><div><span class="state" style="--c:{STATUS[s.state]}">{s.word}</span><span class="soft">{by}</span></div>{"".join(facts)}</div></div>''')
        value = (lambda x: round(progress.MILE / x, 1)) if run else (lambda x: round(x))
        o = base(months(s.history), tip=PACE if run else TIP)
        seen = [value(p.value) for p in s.history] + ([value(s.setting)] if s.setting else [])
        step = 15 if run else 10
        o["yAxis"] = axis(min=min(seen) // step * step, max=-(-max(seen) // step) * step, **({"inverse": True} if run else {}))
        o["yAxis"]["splitNumber"] = 4
        if run:
            o["yAxis"]["axisLabel"][":formatter"] = CLOCK
        o["series"] = [line(name, color, [value(p.value) for p in s.history], areaStyle=None)]
        if s.setting:
            o["series"][0]["markLine"] = mark(value(s.setting), "Zones")
            o["series"][0]["markLine"]["label"]["position"] = "insideStartTop"
        chart(o, 170, "threshold-run" if run else "threshold-ride")
        ui.label("Best evidence of the 90 days before each point, Strava runs included. Up is faster." if run
                 else "Intervals.icu's estimate from your hard efforts. Without one it slides slowly, so a drop can also mean no recent hard ride.").classes("soft")


def draw_easy(s, run):
    color = RUN if run else RIDE
    at = f"{pace(s.reference)} per mile" if run and s.reference else f"{s.reference:.0f} W" if s.reference else ""
    with ui.element("section").classes("tile").props(f'data-testid="easy-{"run" if run else "ride"}"'):
        html(f'<h2>Heart rate at an easy {"pace" if run else "power"}</h2>')
        if not s.easy:
            return ui.label("No session yet with heart rate and at least 12 easy minutes. Sessions that reach Intervals.icu through Strava cannot be read.").classes("soft")
        slope = "" if s.easy_slope is None else f"{s.easy_slope:+.1f} bpm a month"
        html(f'''<div style="display:flex;flex-wrap:wrap;gap:2px 20px;align-items:baseline;margin:6px 0 2px"><div class="big">{s.easy_now:.0f} <small>bpm at {at}</small></div>
<span class="state" style="--c:{STATUS[s.easy_state]}">{s.easy_word}</span><span class="soft">{slope}</span></div>''')
        o = base([], tip=TIP)
        o["xAxis"] = {"type": "time", "axisLine": {"lineStyle": {"color": GRID}}, "axisTick": {"show": False}, "splitLine": {"show": False},
                      "minInterval": 7 * 864e5, "axisLabel": {"color": SOFT, "fontSize": 11, "hideOverlap": True, ":formatter": DAY}}
        o["tooltip"].update({"trigger": "item", ":formatter": DOT})
        o["yAxis"] = axis(scale=True, minInterval=5)
        o["series"] = [{"name": "Session", "type": "scatter", "symbolSize": 10, "itemStyle": {"color": color, "borderColor": CARD, "borderWidth": 2},
                        "data": [[str(p.day), round(p.hr), f"{short(p.day)}: <b>{p.hr:.0f} bpm</b><br>recorded {p.raw:.0f} bpm at {pace(p.work) + ' per mile' if run else f'{p.work:.0f} W'}<br>{p.minutes} easy min"] for p in s.easy]}]
        if s.easy_line:
            o["series"].append({**line("Trend", INK, [[str(s.easy[0].day), round(s.easy_line[0], 1)], [str(s.easy[-1].day), round(s.easy_line[1], 1)]], silent=True), "lineStyle": {"width": 2, "type": "dashed", "color": SOFT}})
        chart(o, 170, "easy-run" if run else "easy-ride")
        drift = "" if s.drift is None else f" Last long one, {short(s.drift_day)}: {s.drift:.0f}% drift from first to second half{', steady' if s.drift < 5 else ', above the 5% of a well-built base'}."
        ui.label(f"Each dot is a session, converted to the same {'pace' if run else 'power'}. Lower means fitter; heat, poor sleep and fatigue raise it.{drift}").classes("soft")


def draw_progress(d):
    p = d.progress
    if not (p.run or p.ride or p.race):
        return
    html('<div class="head">Progress</div>')
    if p.race:
        draw_race(p.race)
    both = [(s, run) for s, run in ((p.run, True), (p.ride, False)) if s]
    with ui.element("div").classes("sports").style(f"--n:{len(both) or 1}"):
        for s, run in both:
            draw_threshold(s, run)
            draw_easy(s, run)


def draw_sleep(page):
    h, day = page.v.health, page.v.health_day
    with ui.element("section").classes("tile flex flex-col gap-1").props('data-testid="vital-sleep"'):
        if not h or not h.sleep:
            html('<h2>Sleep</h2><div class="big">–</div>')
            return ui.label("No sleep data. Wear your watch to bed and sync Apple Health.").classes("soft")
        html(f'<h2>Sleep</h2><div class="big">{h.sleep // 60:.0f}<small> h </small>{h.sleep % 60:.0f}<small> min</small></div>')
        share = h.sleep / dashboard.NEED
        state = "good" if share >= 0.9 else "warn" if share >= 0.75 else "bad"
        html(f'<span class="state" style="--c:{STATUS[state]}">{share:.0%} of {dashboard.NEED // 60} h</span>')
        if day != page.v.today:
            ui.label(f"Night to {short(day)}").classes("soft")
        parts = [(t, c, m) for f, t, c in STAGES if (m := getattr(h, f))]
        if parts:
            html('<div class="stages" role="img" aria-label="Sleep stages">' + "".join(f'<i style="flex:{m:.0f};background:{c}"></i>' for _, c, m in parts) + "</div>").classes("w-full mt-2 mb-1")
            keys([(f"{t} {hm(m)}", c) for t, c, m in parts])


def draw_more(d):
    def card(title, about, name):
        box = ui.element("section").classes("tile").props(f'data-testid="more-{name}"')
        with box:
            html(f'<h2>{title}</h2><div class="soft" style="margin-bottom:8px">{about}</div>')
        return box

    with card("Load each day, coloured by recovery", "Hard days on green are well timed. Hard days on red are the ones to avoid.", "timing"):
        days = d.days[-28:]
        o = base([short(x.day) for x in days])
        o["series"] = [bar("Load", STATUS["idle"], [{"value": round(x.load or 0), "itemStyle": {"color": STATUS[dashboard.recovery_state(x.recovery)]}} for x in days])]
        chart(o, 200, "timing")
        keys([("Recovered", STATUS["good"]), ("Partly", STATUS["warn"]), ("Run down", STATUS["bad"]), ("No score", STATUS["idle"])])

    with card("Load each week against your plan", "Running and riding together, with the plan's target.", "weeks"):
        o = base([short(w.start) for w in d.weeks])
        gap = {"borderColor": CARD, "borderWidth": 1}
        o["series"] = [bar("Run", RUN, [round(w.run) for w in d.weeks], stack="load", itemStyle={"color": RUN, **gap}),
                       bar("Ride", RIDE, [round(w.ride) for w in d.weeks], stack="load", itemStyle={"color": RIDE, "borderRadius": [4, 4, 0, 0], **gap}),
                       {"name": "Target", "type": "scatter", "symbol": "rect", "symbolSize": [22, 3], "itemStyle": {"color": INK}, "data": rounded([w.target for w in d.weeks], 0)}]
        chart(o, 200, "weeks")
        keys([("Run", RUN), ("Ride", RIDE), ("Target", INK)])

    with card("Time in heart rate zones, last 4 weeks", f"From the {d.zones_from} of {d.zones_of} activities with heart rate zones.", "zones"):
        total = sum(d.zones)
        if not total:
            ui.label("No activity with heart rate in the last 4 weeks.").classes("soft")
        else:
            easy = sum(d.zones[:dashboard.EASY_ZONES]) / total
            html(f'<div class="big">{easy:.0%} <small>easy, in zones 1 and 2</small></div>')
            most = max(d.zones)
            html('<div style="display:grid;grid-template-columns:auto 1fr auto;gap:8px 10px;align-items:center;margin-top:12px;font-size:12px">' + "".join(
                f'<span class="soft">Z{i}</span><i style="height:12px;border-radius:0 4px 4px 0;background:{FITNESS};width:{max(100 * m / most, 0.5):.1f}%"></i><span>{hm(m)}</span>'
                for i, m in enumerate(d.zones, 1)) + "</div>").classes("w-full")

    with card("Sleep, last 14 nights", "Hours asleep by stage. A gap is a night without the watch.", "sleep"):
        nights = d.days[-14:]
        if not any(x.sleep for x in nights):
            ui.label("No sleep data from Apple Health yet.").classes("soft")
        else:
            o = base([short(x.day) for x in nights], tip=HOURS)
            hours = lambda f: [round(v / 60, 2) if (v := getattr(x, f)) else None for x in nights]
            o["series"] = [bar(t, c, hours(f), stack="night", itemStyle={"color": c, "borderColor": CARD, "borderWidth": 1}) for f, t, c in STAGES if f != "awake"]
            o["series"][0]["markLine"] = mark(dashboard.NEED / 60, f"Need {dashboard.NEED // 60} h")
            o["yAxis"]["max"] = max(10, max(x.sleep or 0 for x in nights) // 60 + 1)
            chart(o, 200, "sleep")
            keys([(t, c) for f, t, c in STAGES if f != "awake"])


def draw_table(d):
    columns = (("day", "Day"), ("recovery", "Recovery %"), ("load", "Load"), ("fitness", "Fitness"), ("fatigue", "Fatigue"), ("form", "Form"),
               ("hrv", "HRV"), ("resting_hr", "Resting HR"), ("sleep", "Sleep min"))
    with ui.expansion("The numbers behind the charts", icon="table_rows").classes("w-full").props('data-testid="numbers"'):
        ui.table(columns=[{"name": k, "label": t, "field": k, "align": "left" if k == "day" else "right"} for k, t in columns],
                 rows=[{k: short(x.day) if k == "day" else None if (v := getattr(x, k)) is None else round(v) for k, _ in columns} for x in reversed(d.days)],
                 row_key="day", pagination=14).props("flat dense").classes("w-full")


def draw(page):
    v, d = page.v, page.v.dash
    with ui.element("div").classes("dash"):
        with ui.row().classes("w-full items-center justify-between gap-2"):
            with ui.column().classes("gap-0"):
                ui.label(f"{v.today:%A}, {v.today:%B} {v.today.day}").classes("text-lg font-medium")
                ui.label(f"Health synced {v.health_at}" if v.health_at else "Apple Health is not connected yet" if not v.health_key else "Waiting for the first Health data").classes("soft")
            with ui.row().classes("items-center gap-2"):
                if v.health_key:
                    ui.button("Sync Health", icon="sync").props(
                        f'href="shortcuts://run-shortcut?name={quote(shortcut.NAME)}" data-testid="sync-health"').classes("phone")
                else:
                    ui.button("Connect Apple Health", icon="favorite", on_click=lambda: page.tabs.set_value("Settings")).props('outline data-testid="connect-health"')
                ui.button(icon="refresh", on_click=page.reload).props('flat round data-testid="reload" aria-label="Read Intervals.icu again"')
        if d.alert:
            with ui.element("div").classes("pill").props('role="alert" data-testid="alert"'):
                ui.icon("warning").style(f"color:{STATUS['bad']}")
                ui.label(d.alert)
        with ui.element("div").classes("rings"):
            ring("Recovery", d.recovery, "recovery")
            ring("Strain", d.strain, "strain")
            ring("Form", d.form, "form")
        draw_dials(d)
        draw_feel(page)
        with ui.element("section").classes("tile flex flex-row flex-wrap items-center justify-between gap-2").props('data-testid="today-plan"'):
            here = [s for s in v.sessions if s.day == v.today and s.kind != "rest"]
            with ui.column().classes("gap-0"):
                html("<h2>Today's training</h2>")
                for s in here:
                    facts = [f"{s.minutes} min"] * bool(s.minutes) + [f"load {s.load}"] * bool(s.load) + ["done"] * bool(s.done)
                    ui.label(s.name + (": " + ", ".join(facts) if facts else "")).classes("text-sm")
                extra = [a for a in v.unplanned if a.day == v.today]
                for a in extra:
                    ui.label(f"{a.name}: done").classes("text-sm")
                if not here and not extra:
                    away = any(t.start <= v.today <= t.end for t in v.trips)
                    ui.label("Travel day. Nothing planned." if away else "Rest day").classes("text-sm")
                if v.today in v.eased:
                    ui.label(f"Kept easy {v.eased[v.today]}.").classes("soft")
                if any(t.start == v.today + timedelta(1) for t in v.trips):
                    ui.label("You travel tomorrow.").classes("soft")
                if v.checked:
                    ui.label(f"Plan checked {v.checked.at}: {v.checked.text}").classes("soft").props('data-testid="checked"')
            with ui.row().classes("items-center gap-1"):
                if any(s.harder for s in here):
                    ui.button("Keep as planned", on_click=lambda: page.do(do.as_planned)).props('flat no-caps color=teal-4 data-testid="keep-plan"')
                ui.button("Open plan", on_click=lambda: page.tabs.set_value("Plan")).props("flat no-caps color=teal-4")
        draw_trend(page, d)
        with ui.element("div").classes("vitals"):
            month = d.days[-30:]
            tile("Resting heart rate", d.resting_hr, "rhr", [(x.day, x.resting_hr) for x in month], HEART)
            tile("HRV", d.hrv, "hrv", [(x.day, x.hrv) for x in month], HRV)
            draw_sleep(page)
            fit = {x.day: x.fitness for x in d.days}
            rise = [(x.day, x.fitness - w if x.fitness is not None and (w := fit.get(x.day - timedelta(7))) is not None else None) for x in month]
            tile("Fitness ramp", d.ramp, "ramp", rise, FITNESS, 1, "+")
        draw_progress(d)
        html('<div class="head">Load, zones and sleep</div>')
        with ui.element("div").classes("more"):
            draw_more(d)
        draw_table(d)
