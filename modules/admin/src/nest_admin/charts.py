"""The admin panel's line chart: a few series over one axis, drawn as SVG on the server, read by
anyone without script, and by hand with it (``charts.js``: a crosshair that finds the nearest
point, one tooltip with every series' value there, the arrow keys).

    line(series, marks=..., dates=..., labels=..., title=..., unit=..., lang=...)

Its rules: one y-axis (two measures of different scale are two charts); the series' colours in a
fixed order, the first series the first colour (``--series-1``…``--series-8``, validated for
colour blindness in light and dark); 2px lines, a hairline grid; a legend for two series or
more, each series named at its end when there are four or fewer; a table view of every value.
Names and labels are escaped; the tooltip writes them as text.
"""

from __future__ import annotations

import json
import math
from html import escape
from typing import Any

from markupsafe import Markup

W, H = 960, 240  # the viewBox: the SVG keeps its shape, as wide as its box
PAD_L, PAD_T, PAD_B = 52, 12, 26
MOST = 8  # series past these fold away: a ninth colour is never made up
LABELLED = 4  # up to so many series are named at their ends
WORDS = {"ro": {"table": "Tabel", "day": "Ziua"}, "en": {"table": "Table", "day": "Day"}}


def fmt(v: float) -> str:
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


def _nice(lo: float, hi: float, n: int = 4) -> list[float]:
    """Round ticks from lo to hi (the axis reads 0, 50, 100, not 0, 47.3, 94.6)."""
    raw = ((hi - lo) or 1.0) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = math.floor(lo / step) * step
    ticks, v = [], first
    while v < hi + step * 0.999:
        ticks.append(round(v, 10))
        v += step
    return ticks


def line(
    series: dict[str, list[list[float]]],
    *,
    marks: list[dict[str, Any]] | None = None,
    dates: dict[int, str] | None = None,
    labels: dict[str, str] | None = None,
    title: str = "",
    unit: str = "",
    lang: str = "ro",
) -> Markup:
    """Series (name → [[x, value], ...], in their order: the first the first colour) on one axis;
    each mark ({day, said, kind}) a dashed vertical line with its words; ``dates`` names the x
    values (a game day: its date); ``labels`` names the series."""
    curves = {k: sorted(v) for k, v in list(series.items())[:MOST] if v}
    if not curves:
        return Markup("")
    dates, labels = dates or {}, labels or {}
    words = WORDS.get(lang, WORDS["en"])
    named = len(curves) <= LABELLED
    pad_r = 120 if named else 14
    xs = sorted({float(d) for pts in curves.values() for d, _ in pts})
    vals = [v for pts in curves.values() for _, v in pts]
    d0, d1 = xs[0], xs[-1] if xs[-1] != xs[0] else xs[0] + 1
    ticks = _nice(min(min(vals), 0.0), max(vals) if max(vals) != min(min(vals), 0.0) else min(min(vals), 0.0) + 1)
    lo, hi = ticks[0], ticks[-1]
    iw, ih = W - PAD_L - pad_r, H - PAD_T - PAD_B

    def x(d: float) -> float:
        return PAD_L + (d - d0) / (d1 - d0) * iw

    def y(v: float) -> float:
        return PAD_T + ih - (v - lo) / ((hi - lo) or 1) * ih

    def said(d: float) -> str:
        return dates.get(int(d), fmt(d))

    name = {k: labels.get(k, k) for k in curves}
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(title)}" tabindex="0" '
           f'xmlns="http://www.w3.org/2000/svg"><title>{escape(title)}</title>']
    for t in ticks:  # the grid: hairlines, the axis' numbers beside them
        out.append(f'<line class="grid" x1="{PAD_L}" x2="{PAD_L + iw}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>')
        out.append(f'<text class="axis" x="{PAD_L - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{escape(fmt(t))}</text>')
    shown = [xs[0], xs[len(xs) // 2], xs[-1]] if len(xs) > 2 else xs
    for i, d in enumerate(dict.fromkeys(shown)):
        anchor = "start" if i == 0 else ("end" if d == xs[-1] else "middle")
        out.append(f'<text class="axis" x="{x(d):.1f}" y="{H - 8}" text-anchor="{anchor}">{escape(said(d))}</text>')
    for m in marks or []:  # the world's events: a dashed line, its words on hover and in the table
        if d0 <= m.get("day", d0 - 1) <= xs[-1]:
            mx = x(m["day"])
            kind = " ".join(f"mark-{escape(k)}" if i == 0 else escape(k) for i, k in enumerate(str(m.get("kind", "")).split()))
            out.append(f'<line class="mark {kind}" x1="{mx:.1f}" x2="{mx:.1f}" y1="{PAD_T}" y2="{PAD_T + ih}">'
                       f'<title>{escape(said(m["day"]))} · {escape(m.get("said", ""))}</title></line>')
    ends = []
    for i, (k, pts) in enumerate(curves.items(), start=1):
        if len(pts) > 1:
            path = " ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in pts)
            out.append(f'<polyline class="line series-{i}" points="{path}"/>')
        d, v = pts[-1]
        out.append(f'<circle class="dot series-{i}" cx="{x(d):.1f}" cy="{y(v):.1f}" r="4"/>')
        ends.append([y(v), x(d), name[k], v])
    if named:  # each series named at its end, pushed apart where they would touch
        ends.sort(key=lambda e: e[0])
        for j in range(1, len(ends)):
            ends[j][0] = max(ends[j][0], ends[j - 1][0] + 15)
        for ey, ex, label, v in ends:
            out.append(f'<text class="end" x="{ex + 9:.1f}" y="{ey + 4:.1f}">{escape(fmt(v))} '
                       f'<tspan class="end-name">{escape(label[:18])}</tspan></text>')
    out.append(f'<line class="cross" x1="0" x2="0" y1="{PAD_T}" y2="{PAD_T + ih}" visibility="hidden"/></svg>')
    data = {  # for the hover: each x's place and words, each series' values there
        "px": [round(x(d), 1) for d in xs], "xl": [said(d) for d in xs], "unit": unit,
        "s": [{"n": name[k], "i": i, "v": [dict(pts).get(d) for d in xs],
               "py": [round(y(v), 1) if (v := dict(pts).get(d)) is not None else None for d in xs]}
              for i, (k, pts) in enumerate(curves.items(), start=1)],
        "w": W, "h": H, "top": PAD_T, "bottom": PAD_T + ih,
    }
    legend = ""
    if len(curves) > 1:
        legend = '<ul class="chart-legend">' + "".join(
            f'<li><svg class="key" viewBox="0 0 16 4" aria-hidden="true"><line class="series-{i}" x1="0" x2="16" y1="2" y2="2"/></svg>'
            f'{escape(name[k])}</li>' for i, k in enumerate(curves, start=1)) + "</ul>"
    head = "".join(f"<th scope=\"col\">{escape(name[k])}</th>" for k in curves)
    rows = "".join(
        f"<tr><th scope=\"row\">{escape(said(d))}</th>"
        + "".join(f"<td>{escape(fmt(v)) if (v := dict(curves[k]).get(d)) is not None else '—'}</td>" for k in curves)
        + "</tr>" for d in xs)
    table = (f'<details class="chart-table"><summary>{escape(words["table"])}</summary><div class="table-wrap">'
             f'<table><thead><tr><th scope="col">{escape(words["day"])}</th>{head}</tr></thead><tbody>{rows}</tbody></table></div></details>')
    payload = escape(json.dumps(data, ensure_ascii=False))
    return Markup(f'<figure class="line-chart" data-chart="{payload}">{"".join(out)}{legend}'
                  f'<div class="chart-tip" role="status" hidden></div>{table}</figure>')
