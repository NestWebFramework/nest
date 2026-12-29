"""Every act of a site's team stands in its audit log: a walk over the source of every module, over each
route that changes something (the admin panel's and the site's own pages), which fails when one neither
writes to the log nor stands on the lists below, with why."""

import ast
from pathlib import Path

MODULES = Path(__file__).parents[1] / "modules"
WRITES = {"act", "record", "keep"}  # nest_auth's: a route that reaches one of them is recorded
CHANGES = {"post", "put", "patch", "delete"}

# Whole modules that write nothing to the log yet, and why.
APART = {
    "keeper": "a site of its own, with its own table of what was done to the servers",
    "registry": "a site of its own: publishers' own packages; its administrators' acts are still to be recorded",
    "gallery": "still to be recorded",
    "maps": "still to be recorded",
    "redirects": "still to be recorded",
    "translations": "still to be recorded",
    "scheduler": "still to be recorded",
}

# Routes that are nobody's act on the site or on another: what a member does with their own.
OWN = "a member's own, not the team's"
EXPLAINED = {
    "agent": {"__init__.action_run": "the keeper's, by its token: noted in the agent's events and in the keeper's own table"},
    "auth": dict.fromkeys(("web.account_name", "web.account_password", "web.account_sessions", "web.login", "web.logout",
                           "web.password_set", "web.register", "step.way_taken"), OWN),
    "avatars": {"web.another": OWN},
    "chat": dict.fromkeys(("web.act_on", "web.block", "web.post", "web.report"), OWN),
    "comments": {"web.post": OWN},
    "consent": {"__init__.choose": "a visitor's own choice"},
    "contact": {"web.send": "a visitor's own message"},
    "forum": dict.fromkeys(
        ("web.api_new_topic", "web.api_reply", "web.api_thanks", "web.create_topic", "web.follow_board", "web.follow_topic",
         "web.notices_read", "web.poll_vote", "web.push_device", "web.read_all", "web.read_board", "web.reply",
         "web.report_post", "web.settings_save", "web.sign_post", "web.support_topic", "web.thank_post"), OWN),
    "hub": {**dict.fromkeys(("web.read", "web.say", "web.unblock"), OWN), "web.act_on": "the chat records it (judge_message, mute_author)",
            "web.judge_report": "the chat records it (judge_message, lift_mute)"},
    "issues": {"web.add_more": OWN, "web.send": OWN, "web.who": OWN, "web.page_error": "a page tells of its own error"},
    "keys": dict.fromkeys(
        ("web.delete_account", "web.enter_key", "web.invited", "web.key_saved", "web.key_saved_json", "web.my_data",
         "web.new_account", "web.new_key_json", "web.passkey_enter", "web.passkey_enter_options", "web.passkey_register",
         "web.passkey_register_options", "web.panel_enter", "web.panel_options", "web.sign_out_others", "web.sign_out_others_json"), OWN),
    "meetings": {"web.come": OWN},
    "messages": dict.fromkeys(
        ("web.archive", "web.block", "web.bulk", "web.create", "web.delete", "web.dispatch_archive", "web.dispatch_delete",
         "web.dispatch_report", "web.reply", "web.report", "pairs_web.begin", "pairs_web.block", "pairs_web.delete", "pairs_web.drop", "pairs_web.left_delete",
         "pairs_web.left_drop", "pairs_web.read", "pairs_web.report_send", "pairs_web.settings_save", "pairs_web.write"), OWN),
    "proposals": dict.fromkeys(("web.create", "web.review", "web.support"), OWN),
    "push": dict.fromkeys(("web.cancel", "web.subscribe", "web.unsubscribe", "web.waiting"), OWN),
    "rating": {"web.vote": OWN},
    "vouch": dict.fromkeys(("web.answered", "web.have", "web.link", "web.name_chosen", "web.unlink", "web.join_begun",
                            "web.waits_answered"), OWN)
    | {"web.sure": "the accounts module records it (join_accounts)"},
    "seo": dict.fromkeys(("web.suggest", "web.batch_preview"), "it only shows what would be written"),
}  # fmt: skip


def _tree(package: Path) -> dict[str, ast.Module]:
    return {".".join(f.relative_to(package).with_suffix("").parts): ast.parse(f.read_text(encoding="utf-8"))
            for f in sorted(package.rglob("*.py")) if "migrations" not in f.parts}  # fmt: skip


def _known(name: str, tree: ast.Module, package: str, files: dict[str, ast.Module]) -> tuple[dict, dict]:
    """The functions of a file by name (two may share one), and what its imports bring: (file, function), (file, "") for a whole file of the
    package, or ("", name) for what comes from nest_auth."""
    functions: dict[str, list] = {}
    brought = {}
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.setdefault(n.name, []).append(n)
    for n in ast.walk(tree):
        if not isinstance(n, ast.ImportFrom) or not n.module:
            continue
        for a in n.names:
            called = a.asname or a.name
            if n.module in ("nest_auth", "nest_auth.audit"):
                brought[called] = ("", a.name)
            elif n.module == package:
                brought[called] = (a.name, "") if a.name in files else ("__init__", a.name)
            elif n.module.startswith(package + "."):
                brought[called] = (n.module[len(package) + 1 :], a.name)
    return functions, brought


def unrecorded(package: Path) -> set[str]:
    """The functions of the routes that change something and never reach the log ("web.close")."""
    files = _tree(package)
    known = {name: _known(name, tree, package.name, files) for name, tree in files.items()}

    def reaches(at: str, node: ast.AST, seen: set) -> bool:
        if node in seen:
            return False
        seen.add(node)
        brought = known[at][1]
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                to, name = brought.get(n.id, (at, n.id))
            elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in brought:
                file, inner = brought[n.value.id]
                if inner not in ("", "audit"):
                    continue
                to, name = ("", n.attr) if inner == "audit" else (file, n.attr)
            else:
                continue
            if to == "" and name in WRITES:
                return True
            if to in known and any(reaches(to, f, seen) for f in known[to][0].get(name, ())):
                return True
        return False

    out = set()
    for name, (functions, _brought) in known.items():
        for f in (f for same in functions.values() for f in same):
            changes = any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in CHANGES
                          and d.args and isinstance(d.args[0], ast.Constant) for d in f.decorator_list)  # fmt: skip
            if changes and not reaches(name, f, set()):
                out.add(f"{name}.{f.name}")
    return out


def packages():
    return {p.parents[1].name: p for p in sorted(MODULES.glob("*/src/nest_*")) if p.is_dir()}


def test_every_act_is_recorded_or_explained():
    missing = {}
    for module, package in packages().items():
        if module in APART:
            continue
        found = unrecorded(package) - set(EXPLAINED.get(module, {}))
        if found:
            missing[module] = sorted(found)
    assert not missing, f"record them (nest_auth.act, docs/develop/audit-log.md), or say here why not: {missing}"


def test_the_lists_hold_nothing_that_is_no_longer_so():
    there = packages()
    assert set(APART) | set(EXPLAINED) <= set(there)
    for module in APART:
        assert unrecorded(there[module]), f"{module} records everything: take it off the list"
    for module, routes in EXPLAINED.items():
        assert set(routes) <= unrecorded(there[module]), module


def test_the_walk_finds_a_route_that_writes_nothing(tmp_path):
    package = tmp_path / "nest_shop"
    package.mkdir()
    (package / "service.py").write_text("def sell(db): ...\n", encoding="utf-8")
    (package / "acts.py").write_text("from nest_auth import act\n\ndef did(request): return act(request)\n", encoding="utf-8")
    (package / "web.py").write_text(
        "from nest_shop import service\nfrom nest_shop.acts import did\n"
        "@admin.post('/a')\ndef told(request):\n    with did(request):\n        service.sell(1)\n"
        "@admin.post('/b')\nasync def untold(request):\n    await run(service.sell, 1)\n"
        "@admin.get('/c')\ndef page(request): ...\n",
        encoding="utf-8",
    )
    assert unrecorded(package) == {"web.untold"}


def test_the_modules_take_of_auth_only_what_it_exports():
    """A module that reaches into its files cannot be published (nest.boundaries); two did so before."""
    from nest import boundaries  # noqa: PLC0415
    from nest.catalog import Catalog  # noqa: PLC0415

    every = [e for e in Catalog.discover(MODULES.parent / "applications" / "docsite") if MODULES in Path(e.root).resolve().parents]
    assert len(every) > 20
    found = [f for f in boundaries.check(every, every) if "auth's internals" in str(f) or "which auth does not export" in str(f)]
    assert {f.package for f in found} <= {"keys"}, [str(f) for f in found]
