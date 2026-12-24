"""The moderators' page of reported letters: only what somebody reported may be hidden or kept there,
not any letter by its number."""

import textwrap

import pytest
from nest_messages import send_dispatch
from nest_messages import service as messages
from nest_messages.models import Dispatch, Message

from nest import create_app
from test_chat_mute import client, csrf

APP = """
module: {name: sat, id: test.app.sat, type: application, version: 0.1.0}
application: {title: Sat, port: 8000, theme: base, languages: [ro]}
modules:
  - {name: admin, route: /admin}
  - {name: auth, route: /cont}
  - {name: messages, route: /mesaje}
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "sat"
    root.mkdir()
    (root / "module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    return create_app(root, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})


def test_only_a_reported_letter_is_hidden_or_kept(app):
    ana = client(app, "ana@example.ro", name="Ana")
    ion = client(app, "ion@example.ro", name="Ion")
    mod = client(app, "mod@example.ro", roles=("moderator",), name="Mod")
    from nest_auth.sessions import find_user

    a, i = (find_user(ana.db, f"{x}@example.ro").id for x in ("ana", "ion"))
    ana.post("/mesaje/new", data={"to": "ion@example.ro", "subject": "Taină", "body": "Numai pentru tine."}, headers=csrf(ana))
    d = send_dispatch(app.state.nest, "official", a, [i], "Dări", "Birul crește.", seal="Judele", sender_name="Ana", reply_to=a)

    def hidden(kind, n):
        with ana.db.session() as s:
            return s.get(kind, n).hidden

    with ana.db.session() as s:
        m = s.query(Message).one().id
    for do in ("hide", "keep"):
        assert mod.post(f"/admin/messages/{m}", data={"do": do}, headers=csrf(mod)).status_code == 404
        assert mod.post(f"/admin/messages/d/{d.id}", data={"do": do}, headers=csrf(mod)).status_code == 404
    assert not hidden(Message, m) and not hidden(Dispatch, d.id)
    assert "Numai pentru tine." not in mod.get("/admin/messages/").text  # nor read
    # reported by the one who received them: hidden, and the judgement changed later
    assert messages.report(ion.db, m, i, "jignitor") and messages.report_dispatch(ion.db, d.id, i, "jignitor")
    for do, now in (("hide", True), ("keep", False)):
        assert mod.post(f"/admin/messages/{m}", data={"do": do}, headers=csrf(mod), follow_redirects=False).status_code == 303
        assert mod.post(f"/admin/messages/d/{d.id}", data={"do": do}, headers=csrf(mod), follow_redirects=False).status_code == 303
        assert hidden(Message, m) is now and hidden(Dispatch, d.id) is now
