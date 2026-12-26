"""nest.mail: a mail sent through the server NEST_SMTP_URL names (smtplib stood in for), and
nothing sent, nor raised, when it is not said or the server refuses."""

from __future__ import annotations

import asyncio
import smtplib

import pytest

from nest import mail


class FakeSMTP:
    """smtplib.SMTP as a test sees it: what was asked of it, kept on the class."""

    made: list[FakeSMTP] = []
    refuse = False

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.timeout, self.context = host, port, timeout, context
        self.tls = False
        self.login_as = None
        self.sent = []
        self.quit_called = False
        FakeSMTP.made.append(self)

    def starttls(self, context=None):
        self.tls = True

    def login(self, user, password):
        self.login_as = (user, password)

    def send_message(self, message):
        if FakeSMTP.refuse:
            raise smtplib.SMTPRecipientsRefused({})
        self.sent.append(message)

    def quit(self):
        self.quit_called = True


class FakeSMTPSSL(FakeSMTP):
    pass


@pytest.fixture
def fake(monkeypatch):
    FakeSMTP.made = []
    FakeSMTP.refuse = False
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)
    return FakeSMTP


ENV = {"NEST_SMTP_URL": "smtp://site%40example.org:p%3Ass@mail.example.org", "NEST_MAIL_FROM": "Site <site@example.org>"}


def test_a_mail_goes_through_starttls_with_its_reply_address(fake):
    assert mail.configured(ENV)
    assert mail.send("admin@example.org", "Contact: a story", "Hello\nthere", "ana@example.ro", environ=ENV)
    (server,) = fake.made
    assert (server.host, server.port, server.tls) == ("mail.example.org", 587, True)
    assert server.login_as == ("site@example.org", "p:ss") and server.quit_called
    (m,) = server.sent
    assert m["To"] == "admin@example.org" and m["From"] == "Site <site@example.org>"
    assert m["Subject"] == "Contact: a story" and m["Reply-To"] == "ana@example.ro"
    assert m.get_content().strip() == "Hello\nthere"


def test_smtps_is_tls_from_the_first_byte_and_the_timeout_is_a_setting(fake):
    env = {**ENV, "NEST_SMTP_URL": "smtps://mail.example.org", "NEST_SMTP_TIMEOUT": "5"}
    assert mail.send("admin@example.org", "Hi", "x", environ=env)
    (server,) = fake.made
    assert isinstance(server, FakeSMTPSSL) and server.port == 465 and not server.tls
    assert server.login_as is None and server.timeout == 5.0
    assert server.sent[0]["Reply-To"] is None


def test_unset_or_refused_nothing_is_sent_and_nothing_raised(fake):
    assert not mail.configured({})
    assert mail.send("admin@example.org", "Hi", "x", environ={}) is False
    assert mail.send("admin@example.org", "Hi", "x", environ={"NEST_SMTP_URL": ENV["NEST_SMTP_URL"]}) is False
    assert fake.made == []
    fake.refuse = True
    assert mail.send("admin@example.org", "Hi", "x", environ=ENV) is False  # the server said no
    assert fake.made[0].quit_called
    assert mail.send("admin@example.org", "Hi", "x", environ={**ENV, "NEST_SMTP_URL": "http://x"}) is False
    assert mail.send("a@b.org\nBcc: c@d.org", "Hi", "x", environ=ENV) is False  # no header slipped in


def test_the_log_names_nobody_when_the_server_refuses(fake, monkeypatch, caplog):
    said = {"hidden-box@example.org": (550, b"5.1.1 <hidden-box@example.org> unknown")}

    def refuse(self, message):
        raise smtplib.SMTPRecipientsRefused(said)

    monkeypatch.setattr(FakeSMTP, "send_message", refuse)
    assert mail.send("hidden-box@example.org", "Hi", "x", environ=ENV) is False
    assert "SMTPRecipientsRefused" in caplog.text and "550" in caplog.text and "hidden-box" not in caplog.text


def test_a_subject_stays_one_line_and_a_bad_reply_address_is_dropped(fake):
    assert mail.send("admin@example.org", "Hi\nBcc: x@y.org", "x", "a@b.org\nBcc: x@y.org", environ=ENV)
    m = fake.made[0].sent[0]
    assert m["Subject"] == "Hi Bcc: x@y.org" and m["Bcc"] is None and m["Reply-To"] is None


def test_from_async_code_it_is_sent_in_a_thread(fake):
    assert asyncio.run(mail.send_async("admin@example.org", "Hi", "x", environ=ENV))
    assert len(fake.made) == 1
