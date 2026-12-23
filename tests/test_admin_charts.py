"""The admin panel's charts (nest_admin.charts): their shape, their speed, what is escaped, the
gaps left open, the thinning that keeps every peak."""

import json
import math
import re
import time
from html import unescape

import pytest
from nest_admin import charts

T0 = 1782111600  # 22 June 2026, 07:00 UTC


def data(html):
    return json.loads(unescape(re.search(r'data-chart="([^"]*)"', str(html)).group(1)))


def lines(html):
    return re.findall(r'<polyline class="line series-(\d)" points="([^"]*)"', str(html))


def test_the_call_as_it_always_was():
    html = charts.line({"a": [[0, 10], [1, 30], [2, 20]], "b": [[0, 5], [1, 5]]}, marks=[{"day": 1, "said": "Release 2", "kind": "release s0"}],
                       dates={0: "1 May", 1: "2 May", 2: "3 May"}, labels={"a": "Alfa", "b": "Beta"}, title="People", unit="p", lang="en")
    assert str(html).startswith('<figure class="line-chart" data-named data-chart="')
    assert [i for i, _ in lines(html)] == ["1", "2"]
    assert "mark-release s0" in html and "2 May · Release 2" in html and 'class="flag mark-release s0"' in html
    table = re.search(r"<tbody>(.*?)</tbody>", str(html)).group(1)
    assert table.count("<tr>") == 3 and '<th scope="row">3 May</th><td>20</td><td>—</td>' in table
    assert 'height="260"' in html and 'aria-label="People"' in html
    assert str(html).count('class="read-name"') == 2 and "chart-legend" not in html  # the values are the legend, once
    assert not re.search(r"<script| style=| on\w+=", str(html))  # the panel's policy
    assert charts.line({}) == "" and charts.line({"a": []}) == "" and charts.line({"a": [[1, None]]}) == ""
    assert "<circle" in charts.line({"a": [[3, 7]]}) and "chart-tools" not in html


def test_names_and_words_are_escaped():
    bad = '"><script>alert(1)</script>'
    html = str(charts.line({bad: [[0, 1], [1, 2]], "b": [[0, 1], [1, 2]]}, labels={"b": bad}, title=bad, unit=bad, marks=[{"day": 1, "said": bad, "kind": bad}],
                           dates={0: bad}, spans=[{"from": 0, "to": 1, "said": bad, "kind": bad}], limit=1, limit_said=bad, id=bad))
    html += str(charts.spark([[0, 1], [1, 2]], label=bad, unit=bad, limit=1))
    assert "<script" not in html and html.count("&lt;script&gt;alert(1)") > 8
    assert data(html)["s"][0]["k"] == bad  # whole, as text, for the script


def test_a_gap_is_left_open():
    html = charts.line({"a": [[0, 1], [1, 2], [2, None], [3, 4], [4, 5], [5, float("nan")], [6, 9]]})
    assert len(lines(html)) == 2 and 'class="alone series-1"' in html  # two lines, and a value on its own
    assert data(html)["s"][0]["v"] == [1, 2, None, 4, 5, None, 9]
    far = [[0, 1], [60, 1], [120, 1], [900, 1], [960, 1]]
    assert len(lines(charts.line({"a": far}))) == 1 and len(lines(charts.line({"a": far}, gap=300))) == 2
    assert str(charts.spark(far, gap=300)).count("<polyline") == 2


def test_thinned_every_peak_kept():
    points = [[i, math.sin(i / 500)] for i in range(40000)]
    points[12345][1], points[30001][1] = 50, -50
    points[20000][1] = None
    few = charts.thin(points, 900)
    assert len(few) <= 900 and few == sorted(few, key=lambda p: p[0]) and few[0] == points[0] and few[-1] == points[-1]
    assert points[12345] in few and points[30001] in few and points[20000] in few
    assert charts.thin(points[:300], 900) == points[:300]
    html = charts.line({"a": points}, lang="en")
    assert len(data(html)["s"][0]["v"]) <= charts.KEPT and "the highest and the lowest value of each stretch" in html
    assert 50 in data(html)["s"][0]["v"] and "<td>50</td>" in html and str(html).count("<tr>") <= charts.ROWS + 1
    assert len(str(html)) < 250_000


def test_a_day_of_checks_is_quick():
    """Generous: it took over a second when each point looked through all the others."""
    two = {w: [[T0 + i * 60 + s, i % 23] for i in range(1440)] for w, s in (("alfa", 3), ("beta", 9))}

    def took(series):
        begun = time.perf_counter()
        charts.line(series, times="Europe/Bucharest", gap=300)
        return time.perf_counter() - begun

    assert min(took(two) for _ in range(3)) < 0.5
    month = {"alfa": [[T0 + i * 60, i % 23] for i in range(43200)]}
    assert min(took(month) for _ in range(2)) < 3


def test_the_axis_and_its_numbers():
    assert "Axa începe de la 2.500, nu de la zero." in charts.line({"a": [[0, 2510], [1, 2590]]}, zero=False)
    level = charts.line({"a": [[0, 2510], [1, 2590]]})
    assert "data-axis hidden" in level and ">3.000</text>" in level  # from zero, and no note
    assert charts._axis([10000, 10050, 10100], "en") == ["10k", "10.05k", "10.1k"]  # no two alike
    assert charts._axis([0, 0.25, 0.5], "ro") == ["0", "0,25", "0,5"]
    assert charts._nice(0, 3, whole=True) == [0, 1, 2, 3] and charts._nice(0, 90) == [0, 25, 50, 75, 100]
    assert [charts.exact(v, "ro") for v in (2520, 1234567, 13.456, 0.0821, -3)] == ["2.520", "1.234.567", "13,46", "0,0821", "-3"]
    assert [charts.fmt(v) for v in (2520, 0.5, 12000)] == ["2.5k", "0.5", "12k"]
    assert "-0" not in charts.line({"a": [[0, -0.00001], [1, 5]]}, lang="en").split("<tbody>")[1]
    low = charts.line({"a": [[0, -5], [1, -3]]}, lang="en")
    assert ">0</text>" in low and ">-6</text>" in low


def test_moments_are_said_in_their_zone():
    html = charts.line({"a": [[T0 + i * 3600, i] for i in range(25)]}, times="Europe/Bucharest", lang="ro")
    assert '<th scope="row">22 iun, 10:00</th>' in html and ">23 iun</text>" in html and ">Momentul<" in html
    assert data(html)["times"] == "Europe/Bucharest"
    assert data(charts.line({"a": [[T0, 1], [T0 + 60, 2]]}, times="Nowhere/At all"))["times"] == "UTC"
    # the night the hour goes back: the ticks stay on whole hours
    night = 1792875600  # midnight there, 25 October 2026
    ticks = charts._Across(night, night + 86400, {}, "Europe/Bucharest", charts.WORDS["en"], "en").ticks([night, night + 86400])
    assert ticks and all(re.fullmatch(r"\d\d:00|\d+ [A-Z][a-z]{2}", said) for _, said in ticks)


def test_what_else_a_chart_may_carry():
    many = {f"s{i}": [[0, i], [1, i]] for i in range(10)}
    html = charts.line(many, lang="en", zoom=True, id="load", limit=20, limit_said="alert", unit="%",
                       spans=[{"from": -5, "to": 0.5, "said": "down", "kind": "down"}, {"from": 7, "to": 9, "said": "later"}])
    assert "8 series of 10 are shown." in html and 'id="load"' in html and html.count('data-zoom="') == 3
    assert 'aria-label="Zoom in"' in html and "hidden><button" in html  # shown by the script
    assert ">alert 20 %</text>" in html and "span span-down" in html and "shaded: down" in html and "later" not in html
    sent = data(html)
    assert sent["spans"] == [{"a": 0, "b": 0.5, "said": "down", "kind": "span-down"}] and sent["limit"] == 20
    assert "x" in sent["s"][0] and "x" not in sent["s"][1]  # the days they share are sent once
    # a series with nothing measured leaves the others their colours
    assert [i for i, _ in lines(charts.line({"a": [[0, None]], "b": [[0, 1], [1, 2]]}))] == ["2"]


@pytest.mark.parametrize(("last", "low", "past"), [(70, False, False), (90, False, True), (70, True, True), (90, True, False)])
def test_a_tiny_line_is_quiet_until_its_limit(last, low, past):
    html = charts.spark([[0, 60], [1, last]], label="Load", unit="%", limit=80, limit_low=low, lang="en")
    assert ('class="spark quiet past"' in html) is past and ("the limit</span>" in html) is past
    assert f'aria-label="Load: {last} %, between 60 and {last} %, limit 80"' in html and "spark-dot" in html


def test_a_tiny_line_never_guesses_a_colour():
    for points in ([[0, 1], [1, 9]], [[0, 9], [1, 1]]):
        assert 'class="spark quiet"' in charts.spark(points)
    assert charts.spark([[0, 1]]) == "" and charts.spark([[0, 1], [1, None]]) == ""
    assert len(str(charts.spark([[i, i % 7] for i in range(1440)]))) < 4000
