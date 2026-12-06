import pytest

import alert
import store

STATS = {"listed": 10, "fetched": 1, "unchanged": 2, "failed": 3}


@pytest.fixture
def sent(monkeypatch, con):
    out = []
    monkeypatch.setattr(alert, "_send", lambda s, b: out.append((s, b)) or True)
    monkeypatch.setattr(alert, "configured", lambda: True)
    return out


def test_alert_is_deduplicated_and_recovery_is_mailed_once(con, sent):
    alert.raise_alert(con, "x", "boom", STATS)
    alert.raise_alert(con, "x", "boom", STATS)
    assert len(sent) == 1
    alert.resolve(con, "x", STATS)
    alert.resolve(con, "x", STATS)
    assert len(sent) == 2 and "works again" in sent[1][0]
    alert.raise_alert(con, "x", "again", STATS)
    assert len(sent) == 3


def test_alert_repeats_after_the_window(con, sent):
    alert.raise_alert(con, "x", "boom", STATS)
    con.execute("UPDATE alerts SET last_sent = last_sent - ? WHERE source='x'", (21 * 3600,))
    alert.raise_alert(con, "x", "boom", STATS)
    assert len(sent) == 2


def test_quiet_resolve_sends_nothing(con, sent):
    alert.raise_alert(con, "x#docs", "n docs", STATS)
    alert.resolve(con, "x#docs", STATS, quiet=True)
    assert len(sent) == 1
    assert con.execute("SELECT resolved FROM alerts").fetchone()[0] == 1


def test_mail_contains_no_document_text_or_secrets(con, sent, monkeypatch):
    monkeypatch.setenv("SMTP_PASSWORD", "super-secret-pw")
    alert.raise_alert(con, "x", "boom", STATS)
    subject, body = sent[0]
    assert "super-secret-pw" not in subject + body


def test_ports_other_than_587_and_465_are_refused(monkeypatch):
    for bad in ("25", "2525", "abc"):
        monkeypatch.setenv("SMTP_PORT", bad)
        with pytest.raises(ValueError):
            alert._port()
    monkeypatch.setenv("SMTP_PORT", "465")
    assert alert._port() == 465
    monkeypatch.delenv("SMTP_PORT")
    assert alert._port() == 587


def test_send_refuses_port_25_without_connecting(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.org")
    monkeypatch.setenv("ALERT_TO", "ops@example.org")
    monkeypatch.setenv("SMTP_PORT", "25")
    called = []
    monkeypatch.setattr(alert.smtplib, "SMTP", lambda *a, **k: called.append(a))
    assert alert._send("s", "b") is False
    assert not called


def test_test_mail_exit_codes(monkeypatch, capsys):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    assert alert.send_test_mail() == 1
    monkeypatch.setenv("SMTP_HOST", "h")
    monkeypatch.setenv("ALERT_TO", "a@example.org")
    monkeypatch.setattr(alert, "_send", lambda s, b: True)
    assert alert.send_test_mail() == 0
    monkeypatch.setattr(alert, "_send", lambda s, b: False)
    assert alert.send_test_mail() == 1
