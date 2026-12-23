"""The admin panel's charts, drawn as SVG on the server: read by anyone without script, and by
hand with it (``charts.js``: a crosshair, the arrow keys, the zoom, new points as they come).

    line(series, marks=..., dates=..., labels=..., title=..., unit=..., lang=...)
        a few series over one axis; more, all of them optional:
        times="Europe/Bucharest"   the x values are moments (seconds since 1970), said in that zone
        gap=120                    two points further apart than this are not joined
        spans=[{"from", "to", "said", "kind"}]   stretches shaded behind the lines (kind "down": red)
        limit=80, limit_said="alert"             a dashed line across, with its name
        zero=False                 the axis may begin above zero (a note under the chart says so)
        zoom=True                  "−", "+", "All"; drag with the mouse, pinch on a phone
        id="players"               its name for ``nestCharts.add("players", {...})``
        height=260                 in pixels, whatever the width
    spark(points, label=..., limit=...)
        a tiny line for a tile or a table's cell, its last value a dot, red only past its limit

A point is [x, value]; a value of None is a gap: nothing was measured, and the line breaks there.

The rules: one y-axis (two measures of different scale are two charts); the series' colours in a
fixed order, the first series the first colour (``--series-1``…``--series-8``, validated for
colour blindness in light and dark, none of them the red of trouble); 2px lines, a hairline grid;
the values in a line above the graph, which is also the legend; a table view. Words and heights
are in real pixels, the width is the box's own: a phone's chart is as tall as a desktop's. Many
points are thinned for the eye, the highest and the lowest of each stretch always kept. Names and
labels are escaped; the script writes them as text.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta, tzinfo
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from markupsafe import Markup

H = 260  # a chart's height, in pixels
W = 1000  # the width the lines are measured on; the browser stretches them to their box
PAD_T, PAD_B = 18, 24  # the flags above, the days below
MOST = 8  # series past these are left out (and said to be): a ninth colour is never made up
LABELLED = 4  # up to so many series are named at their ends, where there is room
DRAWN = 1200  # points a line is drawn with, at most
KEPT = 6000  # points a chart gives its script, at most (all its series together)
ROWS = 1000  # rows of the table, at most
DAY = 86400
STEPS = (60, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, DAY, 2 * DAY, 7 * DAY, 14 * DAY,
         30 * DAY, 60 * DAY, 90 * DAY, 180 * DAY, 365 * DAY)
WORDS = {
    "ro": {"table": "Tabel", "day": "Ziua", "moment": "Momentul", "last": "Ultima valoare", "lasts": "Ultimele valori",
           "mark": "un semn", "marks": "{n} semne", "axis": "Axa începe de la {v}, nu de la zero.", "limit": "limita",
           "out": "Micșorează", "in": "Mărește", "all": "Tot", "whole": "Tot graficul", "zoom": "Mărirea graficului",
           "rows": "{n} rânduri din {m}: cea mai mare și cea mai mică valoare din fiecare porțiune.",
           "left": "Sunt arătate {n} serii din {m}.", "spark": "{last}, între {lo} și {hi}", "over": "peste limită", "under": "sub limită",
           "limit_at": "limita {v}", "shaded": "umbrit", "months": "ian feb mar apr mai iun iul aug sept oct nov dec"},
    "en": {"table": "Table", "day": "Day", "moment": "Moment", "last": "Latest value", "lasts": "Latest values",
           "mark": "one mark", "marks": "{n} marks", "axis": "The axis starts at {v}, not at zero.", "limit": "limit",
           "out": "Zoom out", "in": "Zoom in", "all": "All", "whole": "The whole chart", "zoom": "The chart's zoom",
           "rows": "{n} rows of {m}: the highest and the lowest value of each stretch.",
           "left": "{n} series of {m} are shown.", "spark": "{last}, between {lo} and {hi}", "over": "over the limit", "under": "under the limit",
           "limit_at": "limit {v}", "shaded": "shaded", "months": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec"},
}
_ZERO = timedelta(0)
SCRIPT_WORDS = ("last", "lasts", "mark", "marks", "axis", "limit", "shaded", "day", "months")  # those charts.js says too

Point = list[Any]  # [x, value], the value None in a gap


# -- numbers ------------------------------------------------------------------

def fmt(v: float) -> str:
    """A number in short (2.5k), for tight places."""
    a = abs(v)
    if a >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if a >= 10_000:
        return f"{v / 1000:.0f}k"
    if a >= 1000:
        return f"{v / 1000:.1f}k"
    if a >= 100 or v == int(v):
        return f"{v:.0f}"
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _written(v: float, decimals: int, lang: str) -> str:
    said = f"{v:,.{decimals}f}"
    if decimals:
        said = said.rstrip("0").rstrip(".")
    if said == "-0":
        said = "0"
    return said.translate(str.maketrans(",.", ".,")) if lang == "ro" else said


def exact(v: float, lang: str = "en") -> str:
    """A number as one reads it (2,520; 13.4; 0.082), in the language's own marks."""
    a = abs(v)
    return _written(v, 0 if a >= 1000 or v == int(v) else 1 if a >= 100 else 2 if a >= 1 else 4, lang)


def _axis(ticks: list[float], lang: str) -> list[str]:
    """The axis' numbers, all in one style: in full under ten thousand, else in k or M, with
    the decimals their step needs (10k, 10.05k: never the same word twice)."""
    top = max(abs(t) for t in ticks)
    by, unit = (1e6, "M") if top >= 1e6 else (1e3, "k") if top >= 1e4 else (1.0, "")
    step = (ticks[1] - ticks[0]) / by if len(ticks) > 1 else 1.0
    decimals = next((d for d in range(9) if abs(round(step, d) - step) < step * 1e-6), 9)
    return [_written(t / by, decimals, lang) + (unit if t else "") for t in ticks]


def _nice(lo: float, hi: float, n: int = 4, *, whole: bool = False) -> list[float]:
    """Round ticks from lo to hi (the axis reads 0, 50, 100, not 0, 47.3, 94.6)."""
    raw = ((hi - lo) or 1.0) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw * 0.999999), 10 * mag)
    if whole and step < 1:  # a count has no halves
        step = 1
    elif whole and step == 2.5:
        step = 5
    first = math.floor(lo / step + 1e-9)
    last = max(math.ceil(hi / step - 1e-9), first + 1)
    return [round(i * step, 10) for i in range(first, last + 1)]


# -- points -------------------------------------------------------------------

def _clean(points: Iterable[Any], gap: float | None) -> list[Point]:
    """The points in their order; a value that is no number is a gap; a gap wider than ``gap``
    gets one in its middle."""
    out: list[Point] = []
    for p in sorted(points, key=lambda p: p[0]):
        x, v = p[0], p[1]
        if v is not None and not math.isfinite(v):
            v = None
        if gap and out and v is not None and out[-1][1] is not None and x - out[-1][0] > gap:
            out.append([(x + out[-1][0]) / 2, None])
        out.append([x, v])
    return out


def thin(points: list[Point], most: int) -> list[Point]:
    """At most about ``most`` of the points (in their order), the same to the eye: of each
    stretch its lowest and its highest, and its gap if it has one; the first and the last."""
    n = len(points)
    if n <= max(most, 8):
        return points
    stretches = max(1, (most - 2) // 3)
    x0 = points[0][0]
    width = ((points[-1][0] - x0) / stretches) or 1
    out = [points[0]]
    lo = hi = none = -1
    at = 0

    def close() -> None:
        out.extend(points[i] for i in sorted({lo, hi, none} - {-1}))

    for i in range(1, n - 1):
        x, v = points[i]
        k = int((x - x0) / width)
        if k != at:
            close()
            lo = hi = none = -1
            at = k
        if v is None:
            none = i if none < 0 else none
        else:
            if lo < 0 or v < points[lo][1]:
                lo = i
            if hi < 0 or v > points[hi][1]:
                hi = i
    close()
    out.append(points[-1])
    return out


def _runs(points: list[Point]) -> list[list[Point]]:
    """The points between the gaps: each run is one line."""
    runs: list[list[Point]] = [[]]
    for p in points:
        if p[1] is None:
            if runs[-1]:
                runs.append([])
        else:
            runs[-1].append(p)
    return [r for r in runs if r]


# -- the x axis ---------------------------------------------------------------

class _Across:
    """What an x is called: a day of a game with its date, a plain number, or a moment."""

    def __init__(self, d0: float, d1: float, dates: dict[int, str], times: Any, words: dict[str, str], lang: str) -> None:
        self.d0, self.d1, self.dates, self.words, self.lang = d0, d1, dates, words, lang
        self.months = words["months"].split()
        self.zone: tzinfo | None = None
        self.times = str(times or "")  # (a zone, or its name)
        if self.times:
            try:
                self.zone = ZoneInfo(self.times)
            except (KeyError, ValueError, OSError):  # an unknown zone
                self.zone, self.times = UTC, "UTC"

    def _day(self, t: datetime, *, year: bool) -> str:
        return f"{t.day} {self.months[t.month - 1]}" + (f" {t.year}" if year else "")

    def said(self, x: float) -> str:
        """In the read-out and the table."""
        if self.zone is not None:
            t = datetime.fromtimestamp(x, self.zone)
            return f"{self._day(t, year=self.d1 - self.d0 > 300 * DAY)}, {t:%H:%M}"
        return self.dates.get(int(x)) or exact(x, self.lang)

    def full(self, x: float) -> str:
        """Said alone: a bare number is a day's."""
        said = self.said(x)
        return said if self.zone is not None or int(x) in self.dates else f"{self.words['day'].lower()} {said}"

    def ticks(self, xs: list[float], n: int = 4) -> list[tuple[float, str]]:
        d0, d1 = self.d0, self.d1
        if self.zone is not None:
            step = next((s for s in STEPS if (d1 - d0) / s <= n), STEPS[-1])
            out = []
            t = d0 + (datetime.fromtimestamp(d0, self.zone).utcoffset() or _ZERO).total_seconds()
            k = math.ceil(t / step)
            while len(out) < 12:
                wall = k * step
                at = wall - (datetime.fromtimestamp(wall, self.zone).utcoffset() or _ZERO).total_seconds()
                if at > d1:
                    break
                there = datetime.fromtimestamp(at, self.zone)
                day = step >= DAY or (there.hour, there.minute) == (0, 0)
                out.append((at, self._day(there, year=step >= 180 * DAY) if day else f"{there:%H:%M}"))
                k += 1
            return out
        if self.dates:  # their names are long: the ends and the middle
            middle = min(xs, key=lambda x: abs(x - (d0 + d1) / 2))
            return [(x, self.said(x)) for x in dict.fromkeys((xs[0], middle, xs[-1]))]
        if len(xs) < 3:
            return [(x, exact(x, self.lang)) for x in xs]
        ticks = _nice(d0, d1, n, whole=all(x == int(x) for x in xs))
        return [(t, exact(t, self.lang)) for t in ticks if d0 <= t <= d1]


# -- the chart ----------------------------------------------------------------

def _kinds(kind: Any, prefix: str) -> str:
    """A mark's kind as classes: its first word prefixed (mark-release), the others as they are."""
    return " ".join(f"{prefix}-{escape(k)}" if i == 0 else escape(k) for i, k in enumerate(str(kind or "").split()))


def _number(v: float) -> float | int:
    """As short as it can be sent."""
    v = round(v, 6)
    return int(v) if v == int(v) else v


def line(
    series: dict[str, list[list[float]]],
    *,
    marks: list[dict[str, Any]] | None = None,
    dates: dict[int, str] | None = None,
    labels: dict[str, str] | None = None,
    title: str = "",
    unit: str = "",
    lang: str = "ro",
    times: Any = "",
    gap: float | None = None,
    spans: list[dict[str, Any]] | None = None,
    limit: float | None = None,
    limit_said: str = "",
    zero: bool = True,
    zoom: bool = False,
    id: str = "",  # noqa: A002 - the element's own word
    height: int = H,
) -> Markup:
    """Series (name → [[x, value], ...], in their order: the first the first colour) on one axis;
    each mark ({day, said, kind}) a flag on a dashed line, its words in the read-out; ``dates``
    names the x values (a game day: its date); ``labels`` names the series. The rest: above."""
    given = {k: v for k, v in series.items() if v}
    cleaned = {k: _clean(v, gap) for k, v in list(given.items())[:MOST]}
    colour = {k: i for i, k in enumerate(cleaned, start=1)}  # (its own, though another has nothing to draw)
    curves = {k: pts for k, pts in cleaned.items() if any(p[1] is not None for p in pts)}
    if not curves:
        return Markup("")
    labels = labels or {}
    words = WORDS.get(lang, WORDS["en"])
    height = max(int(height), 120)
    bottom = height - PAD_B
    name = {k: str(labels.get(k, k)) for k in curves}

    # the axes
    xs = sorted({p[0] for pts in curves.values() for p in pts})
    vals = [p[1] for pts in curves.values() for p in pts if p[1] is not None]
    whole = all(v == int(v) for v in vals)
    d0, d1 = xs[0], xs[-1] if xs[-1] != xs[0] else xs[0] + 1
    ranged = [*vals, *([limit] if limit is not None else []), *([0.0] if zero else [])]
    low, high = min(ranged), max(ranged)
    ticks = _nice(low, high if high != low else low + 1, whole=whole)
    lo, hi = ticks[0], ticks[-1]
    across = _Across(d0, d1, {int(k): str(v) for k, v in (dates or {}).items()}, times, words, lang)

    def x(d: float) -> float:  # in hundredths of the width
        return (d - d0) / (d1 - d0) * 100

    def y(v: float) -> float:  # in pixels
        return PAD_T + (bottom - PAD_T) * (1 - (v - lo) / (hi - lo))

    # behind the lines: the grid, the shaded stretches, the marks
    out = [f'<svg class="chart-svg" width="100%" height="{height}" role="img" aria-label="{escape(title)}" tabindex="0" '
           f'xmlns="http://www.w3.org/2000/svg"><title>{escape(title)}</title>']
    shaded = []
    for s in spans or []:
        a, b = max(s["from"], d0), min(s["to"] if s.get("to") is not None else d1, d1)
        if b < d0 or a > d1 or b < a:
            continue
        shaded.append({"a": a, "b": b, "said": str(s.get("said", "")), "kind": _kinds(s.get("kind"), "span")})
        out.append(f'<rect class="span {shaded[-1]["kind"]}" x="{x(a):.2f}%" y="{PAD_T}" width="{max(x(b) - x(a), 0.15):.2f}%" '
                   f'height="{bottom - PAD_T}"><title>{escape(shaded[-1]["said"])}</title></rect>')
    for t, said in zip(ticks, _axis(ticks, lang), strict=True):
        out.append(f'<line class="grid" x1="0" x2="100%" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                   f'<text class="axis" x="-8" y="{y(t) + 4:.1f}" text-anchor="end">{escape(said)}</text>')
    for d, said in across.ticks(xs):
        at = x(d)
        anchor = "start" if at < 6 else "end" if at > 94 else "middle"
        out.append(f'<text class="axis" x="{at:.2f}%" y="{height - 6}" text-anchor="{anchor}">{escape(said)}</text>')
    flags = []
    for m in marks or []:
        d = m.get("x", m.get("day"))
        if d is None or not d0 <= d <= d1:
            continue
        kind, said = _kinds(m.get("kind"), "mark"), str(m.get("said", ""))
        flags.append({"x": _number(d), "said": said, "kind": kind})
        words_of = f"<title>{escape(across.full(d))} · {escape(said)}</title>"
        out.append(f'<line class="mark {kind}" x1="{x(d):.2f}%" x2="{x(d):.2f}%" y1="{PAD_T - 14}" y2="{bottom}">{words_of}</line>'
                   f'<svg class="flag {kind}" x="{x(d):.2f}%" y="{PAD_T - 14}" overflow="visible"><path d="M0 0h10l-3 4 3 4H0z"/>{words_of}</svg>')
    if limit is not None:
        said = f"{limit_said or words['limit']} {exact(limit, lang)}" + (f" {unit}" if unit else "")
        out.append(f'<line class="limit" x1="0" x2="100%" y1="{y(limit):.1f}" y2="{y(limit):.1f}"/>'
                   f'<text class="limit-said" x="4" y="{y(limit) - 5:.1f}">{escape(said)}</text>')

    # the lines: measured on W, stretched by the browser to their box
    out.append(f'<svg class="chart-lines" width="100%" height="{height}" viewBox="0 0 {W} {height}" preserveAspectRatio="none" overflow="visible">')
    ends, alone = [], []
    for k, pts in curves.items():
        for run in _runs(thin(pts, DRAWN)):
            if len(run) == 1:  # a lone value between two gaps
                alone.append(f'<circle class="alone series-{colour[k]}" cx="{x(run[0][0]):.2f}%" cy="{y(run[0][1]):.1f}" r="2"/>')
                continue
            path = " ".join(f"{x(d) * W / 100:.1f},{y(v):.1f}" for d, v in run)
            out.append(f'<polyline class="line series-{colour[k]}" points="{path}"/>')
    out += ["</svg>", *alone]
    for k, pts in curves.items():
        d, v = next(p for p in reversed(pts) if p[1] is not None)
        out.append(f'<circle class="dot series-{colour[k]}" cx="{x(d):.2f}%" cy="{y(v):.1f}" r="4"/>')
        ends.append([y(v), x(d), name[k], v])
    named = 1 < len(curves) <= LABELLED
    if named:  # each series named at its end, pushed apart where they would touch
        ends.sort(key=lambda e: e[0])
        for j in range(1, len(ends)):
            ends[j][0] = max(ends[j][0], ends[j - 1][0] + 15)
        out.extend(f'<text class="end" x="{ex:.2f}%" dx="9" y="{ey + 4:.1f}">{escape(said[:16])}</text>' for ey, ex, said, _v in ends)
    out.append("</svg>")

    # above: the read-out, which is the legend too
    tail = f" {unit}" if unit else ""
    names = list(dict.fromkeys(s["said"] for s in shaded if s["said"]))
    read = []
    for k, pts in curves.items():
        v = next(p[1] for p in reversed(pts) if p[1] is not None)
        key = (f'<svg class="key" viewBox="0 0 16 4" aria-hidden="true"><line class="series-{colour[k]}" x1="0" x2="16" y1="2" y2="2"/></svg>'
               if len(curves) > 1 else "")
        said = f' <span class="read-name">{escape(name[k])}</span>' if len(curves) > 1 else ""
        read.append(f'<span class="read-item">{key}<span class="read-value"><strong>{escape(exact(v, lang))}</strong>{escape(tail)}</span>{said}</span>')
    rest = across.full(xs[-1]) if len(curves) == 1 and curves[next(iter(curves))][-1][1] is not None else ""
    rest = f"{words['last']}, {rest}" if rest else words["last"] if len(curves) == 1 else words["lasts"]
    told = [f"⚑ {words['mark'] if len(flags) == 1 else words['marks'].replace('{n}', str(len(flags)))}"] if flags else []
    told += [f"{words['shaded']}: {', '.join(names[:2])}"] if names else []
    tools = ""
    if zoom:  # shown by the script: without it they would do nothing
        tools = (f'<span class="chart-tools" role="group" aria-label="{escape(words["zoom"])}" hidden>'
                 f'<button type="button" data-zoom="out" aria-label="{escape(words["out"])}">−</button>'
                 f'<button type="button" data-zoom="in" aria-label="{escape(words["in"])}">+</button>'
                 f'<button type="button" data-zoom="all" aria-label="{escape(words["whole"])}">{escape(words["all"])}</button></span>')
    head = (f'<div class="chart-head"><div class="chart-read{" flagged" if flags or shaded else ""}">'
            f'<div class="read-when"><span class="read-x">{escape(rest)}</span> <span class="read-said">{escape(" · ".join(told))}</span></div>'
            f'<div class="read-values">{"".join(read)}</div></div></div>')

    # below: what the picture does not say by itself, and every value
    notes = [words["axis"].replace("{v}", exact(lo, lang))] if lo > 0 else []
    under = f'<p class="chart-note" data-axis{"" if notes else " hidden"}>{escape(notes[0] if notes else "")}</p>'
    if len(given) > MOST:
        under += f'<p class="chart-note">{escape(words["left"].replace("{n}", str(MOST)).replace("{m}", str(len(given))))}</p>'
    under += _table(curves, name, across, words, unit, lang, flags, shaded)

    share = KEPT // len(curves)
    first: list[Any] | None = None
    sent = []
    for k, pts in curves.items():
        pts = thin(pts, share)
        own = [_number(p[0] - d0) for p in pts]
        one = {"k": k, "n": name[k], "i": colour[k], "v": [None if p[1] is None else _number(p[1]) for p in pts]}
        if own != first:  # (the series mostly share their days: sent once)
            one["x"] = own
        first = own if first is None else first
        sent.append(one)
    data = {"x0": d0, "s": sent, "unit": unit, "lang": lang, "h": height, "top": PAD_T, "bottom": bottom, "zero": zero, "zoom": zoom,
            "named": named, "words": {w: words[w] for w in SCRIPT_WORDS}}
    if across.dates:
        data["dates"] = {int(d): across.dates[int(d)] for d in xs if int(d) in across.dates}
    if across.times:
        data["times"] = across.times
    if gap:
        data["gap"] = gap
    if flags:
        data["marks"] = flags
    if shaded:
        data["spans"] = shaded
    if limit is not None:
        data |= {"limit": limit, "limit_said": limit_said}
    payload = escape(json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str))
    return Markup(f'<figure class="line-chart"{f" id={chr(34)}{escape(id)}{chr(34)}" if id else ""}{" data-named" if named else ""} data-chart="{payload}">'
                  f'{head}<div class="chart-plot">{"".join(out)}</div>{tools}{under}</figure>')


def _table(curves: dict[str, list[Point]], name: dict[str, str], across: _Across, words: dict[str, str], unit: str, lang: str,
           flags: list[dict[str, Any]], shaded: list[dict[str, Any]]) -> str:
    """Every value (of very many, the highest and the lowest of each stretch), the marks and the
    shaded stretches in words."""
    there = [dict(pts) for pts in curves.values()]
    measured = {x for of in there for x, v in of.items() if v is not None}
    rows = sorted(measured)
    note = ""
    if len(rows) > ROWS:
        rows = sorted({p[0] for pts in curves.values() for p in thin(pts, ROWS // len(curves)) if p[1] is not None})
        note = f'<p class="chart-note">{escape(words["rows"].replace("{n}", exact(len(rows), lang)).replace("{m}", exact(len(measured), lang)))}</p>'
    said = [(f["x"], f"{across.full(f['x'])} · {f['said']}") for f in flags]
    said += [(s["a"], f"{across.full(s['a'])} – {across.full(s['b'])} · {s['said']}") for s in shaded]
    marks = "".join(f"<li>{escape(text)}</li>" for _x, text in sorted(said, key=lambda m: m[0]))
    head = "".join(f'<th scope="col">{escape(name[k])}{escape(f" ({unit})") if unit else ""}</th>' for k in curves)
    body = "".join(
        f'<tr><th scope="row">{escape(across.said(d))}</th>'
        + "".join(f"<td>{'—' if (v := of.get(d)) is None else escape(exact(v, lang))}</td>" for of in there) + "</tr>" for d in rows)
    return (f'<details class="chart-table"><summary>{escape(words["table"])}</summary>{f"<ul class={chr(34)}chart-marks{chr(34)}>{marks}</ul>" if marks else ""}{note}'
            f'<div class="table-wrap"><table><thead><tr><th scope="col">{escape(words["moment"] if across.zone is not None else words["day"])}</th>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div></details>')


# -- the tiny line ------------------------------------------------------------

def spark(points: list[list[float]], *, label: str = "", unit: str = "", limit: float | None = None, limit_low: bool = False,
          gap: float | None = None, lang: str = "ro") -> Markup:
    """A tiny line in one quiet colour, its last value a dot, the gaps left open. With a ``limit``
    (a dashed line) it turns red once the last value is past it, and says so in a word;
    ``limit_low``: past is under it. ``label`` begins its text for those who hear the page."""
    pts = _clean(points, gap)
    vals = [p[1] for p in pts if p[1] is not None]
    if len(vals) < 2:
        return Markup("")
    words = WORDS.get(lang, WORDS["en"])
    last = vals[-1]
    ranged = [*vals, *([limit] if limit is not None else [])]
    lo, hi = min(ranged), max(ranged)
    x0, x1 = pts[0][0], pts[-1][0]
    w, h = 120, 28

    def x(d: float) -> float:  # both in hundredths: the picture is as big as its box
        return 1 + (d - x0) / ((x1 - x0) or 1) * 95

    def y(v: float) -> float:
        return 88 - (v - lo) / ((hi - lo) or 1) * 76

    past = limit is not None and (last < limit if limit_low else last > limit)
    tail = f" {unit}" if unit else ""
    said = words["spark"].format(last=exact(last, lang) + tail, lo=exact(min(vals), lang), hi=exact(max(vals), lang) + tail)
    if limit is not None:
        said += f", {words['limit_at'].format(v=exact(limit, lang))}"
    word = words["under" if limit_low else "over"] if past else ""
    said = f"{label}: {said}" if label else said
    lines = "".join(
        '<polyline points="' + " ".join(f"{x(d) * w / 100:.1f},{y(v) * h / 100:.1f}" for d, v in (r if len(r) > 1 else [r[0], r[0]])) + '"/>'
        for r in _runs(thin(pts, w)))
    at = next(p[0] for p in reversed(pts) if p[1] is not None)
    line_at = f'<line class="spark-limit" x1="0" x2="100%" y1="{y(limit):.1f}%" y2="{y(limit):.1f}%"/>' if limit is not None else ""
    return Markup(
        f'<svg class="spark quiet{" past" if past else ""}" role="img" aria-label="{escape(said)}" xmlns="http://www.w3.org/2000/svg">'
        f'<title>{escape(said)}</title>{line_at}<svg class="spark-lines" width="100%" height="100%" viewBox="0 0 {w} {h}" preserveAspectRatio="none">{lines}</svg>'
        f'<circle class="spark-dot" cx="{x(at):.1f}%" cy="{y(last):.1f}%" r="2.5"/></svg>'
        + (f'<span class="spark-past">{escape(word)}</span>' if word else ""))
