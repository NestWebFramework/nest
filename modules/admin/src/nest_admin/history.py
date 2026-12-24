"""What the panel's own acts are called in the audit log (auth's ``audit.acts`` and ``audit.names``):
settings, modules, languages, themes, blocks."""

from __future__ import annotations

from typing import Any

from nest import translator
from nest.i18n import LANGUAGE_NAMES


def _yes_no(s: Any, before: str, after: str) -> tuple[str, str]:
    """A setting's values: a switch in words, the others as they are."""
    words = {"True": s._("on"), "False": s._("off"), "changed": s._("changed")}
    return words.get(before, before), words.get(after, after)


ACTS: dict[str, Any] = {
    "panel.settings": ("Setting changed", _yes_no),
    "panel.version": "Module's version chosen",
    "panel.add": "Module added",
    "panel.enable": "Module enabled",
    "panel.disable": "Module disabled",
    "panel.uninstall": "Module uninstalled",
    "panel.migrate": "Module's tables migrated",
    "panel.menu_link": "Link put in a menu",
    "panel.language_add": "Language added",
    "panel.language_remove": "Language taken away",
    "panel.language_default": "Default language changed",
    "panel.theme": "Theme changed",
    "panel.block_placed": "Block placed",
    "panel.block_moved": "Block moved",
    "panel.block_set": "Block set",
    "panel.block_removed": "Block taken away",
}


def names(asked: tuple[Any, set[tuple[str, str]]]) -> dict[tuple[str, str], dict[str, Any]]:
    """The settings, packages and languages the log speaks of, as their pages call them."""
    request, wanted = asked
    nest, tr = request.app.state.nest, translator(request)
    kinds = {t.partition(":")[0] for t, _scope in wanted}
    titles = {u.name: u.entry.manifest.module.title or u.name for u in nest.plan.units} | dict(getattr(nest, "installed_themes", {}))
    specs = {key: (owner, name, spec) for key, owner, name, spec in nest.settings.specs()} if "setting" in kinds else {}

    def package(name: str) -> str:
        return tr.about(name, "title", titles.get(name, name))

    out: dict[tuple[str, str], dict[str, Any]] = {}
    for target, scope in wanted:
        kind, _, name = target.partition(":")
        said = ""
        if kind == "setting" and name in specs:
            owner, short, spec = specs[name]
            said = f"{package(owner)}: {tr.scoped(owner)[0](spec.label or short)}"
        elif kind in ("module", "theme"):
            said = package(name)
        elif kind == "language":
            said = LANGUAGE_NAMES.get(name, name)
        elif kind == "block":
            module, _, block = name.partition(".")
            said = tr.about(module, f"block.{block}", block)
        if said:
            out[target, scope] = {"name": said}
    return out
