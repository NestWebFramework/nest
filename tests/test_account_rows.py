"""What becomes of every row that says whose it is, when an account is deleted (account.forget, then the account) and when
it is made one with another (account.join).

Every whole number of every table of these modules is in one of the two lists below: a column that holds an account's number,
with its answer, or a number of something else. A table added later, or a column, fails here until it has one."""

import itertools
from datetime import timedelta

import pytest
from nest_auth import join_accounts, remove_account
from nest_auth.models import utcnow
from nest_auth.sessions import create_keyless
from nest_chat import service as chat
from nest_forum import community
from nest_forum import service as forum
from nest_keys import service as keys
from nest_keys.models import Invite
from nest_meetings import service as meetings
from nest_messages import pairs
from nest_messages.models import Dispatch, Group, Shown
from nest_proposals import service as proposals
from sqlalchemy import MetaData, text
from test_joining import KEY, KEY2, RECEIVER
from test_vouch import CLUB, Site, make

GONE = "the row goes"
NOBODY = "the row stays, and is nobody's"
OTHER = "the other account's"  # (at joining)
LOG = "the log keeps numbers, for good"
WRITTEN = "stays as written, with its number: an application that promises more deletes it first (nest_forum.erase, …)"
LETTERS = "of the module's other setting (letters, not pairs), where the application keeps them"
REFUSED = "an account with it is not joined"

# table: {column: (when the account is deleted, when it is made one with another)}
ACCOUNTS = {
    "auth_audit": {"user_id": (LOG, LOG), "account": (LOG, LOG)},
    "auth_audit_words": {"account": (GONE, OTHER)},
    "auth_grant": {"user_id": (GONE, REFUSED), "by": (NOBODY, OTHER)},
    "auth_held_name": {"user_id": (GONE, OTHER)},
    "auth_password_link": {"user_id": (GONE, GONE), "by": (NOBODY, OTHER)},
    "auth_role_permission": {"changed_by": (NOBODY, OTHER)},
    "auth_session": {"user_id": (GONE, GONE)},
    "avatars_motif": {"user_id": (NOBODY, OTHER)},  # (held a while, then given again)
    "chat_block": {"user_id": (GONE, OTHER)},
    "chat_message": {"user_id": (NOBODY, OTHER)},  # (the hub's rooms: the message goes)
    "chat_mute": {"user_id": (GONE, OTHER), "by_user_id": (NOBODY, OTHER)},
    "chat_mute_in": {"user_id": (GONE, OTHER), "by_user_id": (NOBODY, OTHER)},
    "chat_report": {"user_id": (NOBODY, OTHER)},  # (one judged goes)
    "chat_sign": {"user_id": (GONE, OTHER)},
    "comments_comment": {"user_id": (WRITTEN, OTHER)},
    "contact_message": {"user_id": (GONE, OTHER)},
    "content_entry": {"author_id": (NOBODY, OTHER)},
    "content_media": {"uploaded_by": (NOBODY, OTHER)},
    "content_revision": {"author_id": (NOBODY, OTHER)},
    "forum_board_follow": {"user_id": (GONE, OTHER)},
    "forum_mark": {"user_id": (GONE, OTHER)},
    "forum_moderator": {"user_id": (GONE, REFUSED)},
    "forum_mute": {"user_id": (GONE, OTHER), "by_id": (NOBODY, OTHER)},
    "forum_mute_in": {"user_id": (GONE, OTHER), "by_id": (NOBODY, OTHER)},
    "forum_notice": {"user_id": (GONE, OTHER), "actor_id": (NOBODY, OTHER)},
    "forum_poll_vote": {"user_id": (GONE, OTHER)},
    "forum_post": {"author_id": (WRITTEN, OTHER)},
    "forum_post_edit": {"editor_id": (NOBODY, OTHER)},
    "forum_prefs": {"user_id": (GONE, OTHER)},
    "forum_profile": {"user_id": (GONE, OTHER)},
    "forum_push_endpoint": {"user_id": (GONE, GONE)},
    "forum_read": {"user_id": (GONE, OTHER)},
    "forum_report": {"reporter_id": (NOBODY, OTHER)},  # (one judged goes)
    "forum_thanks": {"user_id": (GONE, OTHER)},
    "forum_topic": {"author_id": (WRITTEN, OTHER), "last_author_id": (WRITTEN, OTHER)},
    "forum_topic_follow": {"user_id": (GONE, OTHER)},
    "hub_look": {"user_id": (GONE, OTHER)},
    "hub_notice": {"user_id": (GONE, OTHER)},
    "hub_read": {"user_id": (GONE, OTHER)},
    "issues_issue": {"user_id": (WRITTEN, OTHER)},
    "keys_account_key": {"user_id": (GONE, GONE)},
    "keys_challenge": {"user_id": (GONE, GONE)},
    "keys_invite": {"used_by": (NOBODY, OTHER)},
    "keys_passkey": {"user_id": (GONE, GONE)},
    "meetings_coming": {"user_id": (GONE, OTHER)},
    "meetings_meeting": {"by_id": (NOBODY, OTHER)},
    "messages_block": {"user_id": (GONE, OTHER), "blocked_id": (GONE, OTHER)},
    "messages_choice": {"user_id": (GONE, OTHER)},
    "messages_conversation": {"starter_id": (NOBODY, OTHER)},
    "messages_delivery": {"user_id": (LETTERS, OTHER)},
    "messages_dispatch": {"sender_id": (LETTERS, OTHER), "reply_to": (LETTERS, OTHER)},
    "messages_dispatch_report": {"reporter_id": (LETTERS, OTHER)},
    "messages_group": {"head_id": (LETTERS, OTHER)},
    "messages_group_invite": {"user_id": (LETTERS, OTHER)},
    "messages_group_member": {"user_id": (LETTERS, OTHER)},
    "messages_message": {"sender_id": (NOBODY, OTHER), "not_for": (NOBODY, OTHER)},
    "messages_participant": {"user_id": (GONE, OTHER)},
    "messages_report": {"reporter_id": (LETTERS, OTHER)},
    "messages_shown": {"sender_id": (GONE, OTHER), "reporter_id": (NOBODY, OTHER)},
    "messages_shown_line": {"sender_id": (GONE, OTHER)},
    "proposals_proposal": {"author_id": (NOBODY, OTHER)},
    "proposals_review": {"user_id": (GONE, OTHER)},
    "track_step": {"by_id": (NOBODY, OTHER)},
    "track_support": {"user_id": (GONE, OTHER)},
    "vouch_identity": {"user_id": (GONE, OTHER)},
}
# whole numbers that are no account's: counts, places in a list, sizes, and numbers of other things
NUMBERS = {
    "auth_audit": {"of_id"}, "auth_audit_words": {"audit_id"}, "auth_session": {"slide_days"},
    "avatars_motif": {"changes", "colour", "motif"}, "avatars_turn": {"n"},
    "chat_member": {"last_read"}, "chat_message": {"reply_to", "version"}, "comments_comment": {"legacy_id"}, "contact_mail_place": {"place"}, "contact_photo": {"height", "size", "width"},
    "content_entry": {"legacy_id", "position"}, "content_entry_term": {"position"}, "content_media": {"legacy_id", "size"},
    "content_menu_item": {"position"}, "content_term": {"legacy_id"},
    "forum_board": {"position"}, "forum_mark": {"board_id"}, "forum_poll_option": {"position"},
    "forum_post_image": {"height", "size", "width"}, "forum_topic": {"posts", "views"},
    "hub_notice": {"message_id"}, "hub_read": {"last_read"}, "hub_room": {"position"}, "issues_error": {"count"}, "issues_issue": {"duplicate_of"},
    "keys_account_key": {"saved"}, "keys_invite": {"used", "uses"}, "keys_passkey": {"sign_count", "synced"},
    "messages_dispatch": {"recipients"}, "messages_group": {"conversation_id"}, "messages_message": {"reply_to"}, "messages_participant": {"cleared_id", "read_id"},
    "messages_shown": {"message_id"}, "messages_shown_line": {"message_id"},
    "proposals_proposal": {"open_from", "topic_id", "version"}, "proposals_review": {"post_id", "stars", "version"}, "proposals_version": {"n"},
    "track_joined": {"into_item", "item"}, "track_link": {"item", "other"}, "track_step": {"item"}, "track_support": {"item"},
    "track_tag": {"position"}, "track_tagged": {"item"},
}  # fmt: skip


@pytest.fixture
def club(tmp_path):
    whole = RECEIVER.replace("  - {name: comments,", "  - {name: content, route: /}\n  - {name: media, route: /media}\n  - {name: comments,")
    whole = whole.replace("  - {name: comments,", "  - {name: meetings, route: /meetings}\n  - {name: comments,")
    whole += "  nest.search: {providers: [search-sqlite]}\n  nest.storage: {providers: [storage-local]}\n"
    return Site(make(tmp_path, "club", whole, NEST_CLUB__VOUCH__KEYS=f"north={KEY}, south={KEY2}, west={KEY}"), CLUB)


def tables(db):
    meta = MetaData()
    meta.reflect(db.engine())
    return {t.name: t for t in meta.sorted_tables}


def whole_numbers(table):
    """Its columns of whole numbers that no foreign key says the meaning of (but one to the accounts), nor its own number."""
    for c in table.columns:
        points = {f.column.table.name for f in c.foreign_keys}
        if c.type.python_type is int and (not points or "auth_user" in points) and not (c.name == "id" and c.primary_key):
            yield c.name


def test_every_number_of_an_account_has_an_answer(club):
    there = {name: set(whole_numbers(t)) for name, t in tables(club.db).items()}
    said = {name: {*ACCOUNTS.get(name, ()), *NUMBERS.get(name, ())} for name in there}
    new = {name: sorted(there[name] - said[name]) for name in there if there[name] - said[name]}
    assert not new, f"is it an account's number? then what becomes of it: {new}"
    old = {name: sorted({*ACCOUNTS.get(name, ()), *NUMBERS.get(name, ())} - there.get(name, set())) for name in {*ACCOUNTS, *NUMBERS}}
    assert not {k: v for k, v in old.items() if v}


# --- the answers are so -----------------------------------------------------------------------------


@pytest.fixture
def three(club):
    return tuple(create_keyless(club.db, name).id for name in ("Ileana", "Ilinca", "Tudor"))


def filled(club, uid, third, without=()):
    """A row for each of these columns, saying ``uid``'s number: {(table, column): the rows that do}. The things they are
    about (a post, a room's message) are the third's."""
    db, nest = club.db, club.nest
    held = meetings.make(db, "members", {"en": "Chess"}, starts=utcnow() + timedelta(days=1), by=third)
    b = forum.ensure_board(db, "Chess")
    t, p = forum.start_topic(db, b, third, "Theirs", "Opening")
    community.open_poll(db, t.id, "Which?", ["a", "b"])
    known = {"post_id": p.id, "topic_id": t.id, "board_id": b.id, "option_id": community.poll(db, t.id, None)["options"][0]["id"]}
    known["meeting_id"] = held
    known["message_id"] = [chat.say(db, "hub.lounge", f"u{third}", "Tudor", "Hi", user_id=third)["id"] for _ in (1, 2)][-1]
    known["conversation_id"] = pairs.write(db, uid, third, "Hi").conversation_id
    assert pairs.write(db, third, uid, "Hi").id == known["message_id"]  # (one number for both tables)
    with db.session() as s, s.begin():
        sent, group = Dispatch(kind="official", sender_id=third, body="Hi", subject="", recipients=1), Group(name="Players", head_id=third)
        shown = Shown(message_id=99, sent_at=utcnow(), sender_id=third, reporter_id=uid)
        asked = Group(name="Others", head_id=third)
        s.add_all([sent, group, shown, asked])
        s.flush()
        known |= {"dispatch_id": sent.id, "shown_id": shown.id}
        group_id, other_group = group.id, asked.id
    state = nest.module_state["proposals"]
    about, _p = forum.start_topic(db, proposals.board(state["host"], state["shelves"]["chess"]), third, "Theirs", "Opening", part="opening")
    known["proposal_id"] = proposals.add_idea(db, state["shelves"]["chess"], "Theirs", about.id, author_id=third).id
    others, found = itertools.count(1000), {}
    with db.engine().begin() as conn:
        for name, table in tables(db).items():
            for column in ACCOUNTS.get(name, ()):
                if (name, column) in without:
                    continue
                known["group_id"] = other_group if name == "messages_group_invite" else group_id
                row = {}
                for c in table.columns:
                    kind = c.type.python_type
                    if c.name in ACCOUNTS[name]:
                        row[c.name] = uid if c.name == column else third
                    elif c.name in known:
                        row[c.name] = known[c.name]
                    elif c.name == "entry_id":
                        row[c.name] = conn.execute(text("SELECT id FROM content_entry LIMIT 1")).scalar()
                    elif c.name == "id" and kind is int or c.nullable:
                        continue
                    elif kind is bool:
                        row[c.name] = False
                    else:
                        later = utcnow() + timedelta(days=1)
                        row[c.name] = later if kind.__name__ == "datetime" else next(others) if kind is int else b"x" if kind is bytes else {} if kind is dict else f"x{next(others)}"
                theirs = text(f'SELECT rowid FROM {name} WHERE "{column}" = :u')
                if conn.execute(theirs, {"u": uid}).first() is None:  # (one there is already will do)
                    conn.execute(table.insert().values(**row))
                found[name, column] = [r for (r,) in conn.execute(theirs, {"u": uid})]
                assert found[name, column], (name, column)
    return found


def now_say(db, name, column, rows):
    with db.engine().connect() as conn:
        return {v for r in rows for (v,) in conn.execute(text(f'SELECT "{column}" FROM {name} WHERE rowid = :r'), {"r": r})}


def ends(club, rows, ids):
    """What the rows say now, in the words of the lists (``ids``: a number → its words)."""
    db, all_ = club.db, tables(club.db)
    out = {}
    for (name, column), found in rows.items():
        alone = [c.name for c in all_[name].primary_key.columns] == [column]  # (the account's number is the row's: it moves with it)
        said = now_say(db, name, column, [*found, *(ids if alone else ())])
        out[name, column] = GONE if not said else "/".join(sorted({NOBODY if v in (None, 0) else ids.get(v, str(v)) for v in said}))
    return out


def test_an_account_deleted(club, three):
    uid, _other, third = three
    rows = filled(club, uid, third)
    club.nest.gather("account.forget", uid, strict=True)
    remove_account(club.db, uid)
    want = {(name, column): said if said in (GONE, NOBODY) else "stays" for name, columns in ACCOUNTS.items() for column, (said, _j) in columns.items()}
    got = ends(club, rows, {uid: "stays"})
    assert {at: v for at, v in got.items() if v != want[at]} == {}


def test_an_account_made_one_with_another(club, three):
    uid, other, third = three
    refused = {(name, column) for name, columns in ACCOUNTS.items() for column, (_f, said) in columns.items() if said == REFUSED}
    rows = filled(club, uid, third, refused)
    join_accounts(club.nest, club.db, uid, other)
    want = {(name, column): said if said in (GONE, OTHER) else "stays" for name, columns in ACCOUNTS.items() for column, (_f, said) in columns.items()}
    got = ends(club, rows, {uid: "stays", other: OTHER})
    assert {at: v for at, v in got.items() if v != want[at]} == {}


def test_the_numbers_kept_in_words(club, three):
    """An account's number inside a text: who speaks in the chat (u<number>), the two of a conversation, the accounts an
    invitation made."""
    uid, other, third = three
    db = club.db
    code = keys.new_invite(db, "tester", 7, allowed=["tester"], uses=3)

    def made(*ids):
        with db.session() as s, s.begin():
            s.get(Invite, keys.invite_id(code)).accounts = " ".join(map(str, ids))

    def lists():
        return keys.list_invites(db)[0]["accounts"]

    chat.block(db, third, f"u{uid}")
    chat.say(db, "site.lounge", f"u{uid}", "Ileana", "Hi", user_id=uid)
    made(f"{uid}{third}", uid, third)  # (a longer number that begins as theirs is another's)
    join_accounts(club.nest, db, uid, other)
    assert chat.blocked(db, third) == {f"u{other}"} and lists() == [int(f"{uid}{third}"), other, third]
    pairs.write(db, other, third, "Hi")
    club.nest.gather("account.forget", other, strict=True)
    remove_account(db, other)
    assert not chat.blocked(db, third) and lists() == [int(f"{uid}{third}"), third]
    assert pairs.between(db, third, other) is None and [r.talk.other for r in pairs.talks(db, third)[0]] == [None]
