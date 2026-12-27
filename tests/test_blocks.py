"""One block of a page: its own, or one of the templates it extends (a theme's page over
another theme's, as morlaca-heritage's listing over morlaca-valley's)."""

import pytest
from jinja2 import DictLoader, Environment

from nest.templating import NoBlock, render_block

PAGES = {
    "layout.html": "<html>{% block content %}{% endblock %}</html>",
    "list.html": '{% extends "layout.html" %}{% set shown = "rows" %}'
    "{% block content %}<h1>all</h1>{% block listing %}<ul>{{ shown }} {{ n }}</ul>{% endblock %}{% endblock %}",
    "over.html": '{% extends "list.html" %}',
    "third.html": '{% extends "over.html" %}{% block content %}new {{ super() }}{% endblock %}',
    "own.html": '{% extends "over.html" %}{% block listing %}own, {{ super() }}{% endblock %}',
}


@pytest.fixture
def env():
    return Environment(loader=DictLoader(PAGES), autoescape=True)


@pytest.mark.parametrize("name", ["list.html", "over.html", "third.html"])
def test_a_block_of_the_template_it_extends(env, name):
    assert render_block(env, name, "listing", {"n": 2}) == "<ul>rows 2</ul>"


def test_the_nearest_template_s_block_is_the_one(env):
    assert render_block(env, "own.html", "listing", {"n": 2}) == "own, <ul>rows 2</ul>"
    assert render_block(env, "third.html", "content", {"n": 2}).startswith("new <h1>all</h1>")


def test_no_such_block(env):
    with pytest.raises(NoBlock):
        render_block(env, "over.html", "nothing", {})
