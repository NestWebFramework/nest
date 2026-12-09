"""pwa: an app's name may carry the address it is installed from (a game's worlds, each its app)."""

from __future__ import annotations

from nest_pwa import core


def test_a_name_takes_the_subdomain_it_is_installed_from():
    assert core.named("Voievodate · {subdomain}", "alfa.voievodate.ro") == "Voievodate · Alfa"
    assert core.named("Voievodate · {subdomain}", "voievodate.ro") == "Voievodate"  # the bare domain: no separator left
    assert core.named("Voievodate · {subdomain}", "www.voievodate.ro") == "Voievodate"
    assert core.named("{subdomain}", "beta.voievodate.ro:443") == "Beta"
    assert core.named("Transportul.ro", "app.transportul.ro") == "Transportul.ro"  # no placeholder: as it is
