"""E-mail alerts of the crawler (SMTP, configuration only through environment variables).

    SMTP_HOST, SMTP_PORT (587 = STARTTLS, 465 = implicit TLS; every other port, port 25 included, is refused)
    SMTP_USER, SMTP_PASSWORD, ALERT_FROM, ALERT_TO (comma separated)
    Test: python crawler.py --test-mail

Without SMTP_HOST / ALERT_TO no mail is sent; the alert is only logged. Nothing is hard-coded and the password
is never logged. Mails contain only the source name, the kind of problem and counts (no document content).

State lives in the table `alerts` (one row per key): an open alert is repeated at most every
ALERT_REPEAT_HOURS (default 20); when the source runs fine again, one recovery mail is sent.
Keys containing '#' (e.g. 'elcom#docs') stand for "degraded" (single defective documents), the others for "failed".
"""

from __future__ import annotations

import logging
import os
import smtplib
import sqlite3
import ssl
import time
from email.message import EmailMessage

log = logging.getLogger("porygon.alert")

REPEAT_HOURS = float(os.environ.get("ALERT_REPEAT_HOURS", "20"))


ALLOWED_PORTS = (465, 587)


def configured() -> bool:
    return bool(os.environ.get("SMTP_HOST") and os.environ.get("ALERT_TO"))


def _port() -> int:
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
    except ValueError:
        raise ValueError("SMTP_PORT must be 587 (STARTTLS) or 465 (TLS)") from None
    if port not in ALLOWED_PORTS:
        raise ValueError("SMTP_PORT must be 587 (STARTTLS) or 465 (TLS); port 25 and others are refused")
    return port


def _send(subject: str, body: str) -> bool:
    if not configured():
        log.warning("ALERT (no SMTP configured, not sent): %s | %s", subject, body.replace("\n", " "))
        return False
    host = os.environ["SMTP_HOST"]
    try:
        port = _port()
    except ValueError as exc:
        log.error("alert mail not sent: %s", exc)
        return False
    user, pw = os.environ.get("SMTP_USER", ""), os.environ.get("SMTP_PASSWORD", "")
    sender = os.environ.get("ALERT_FROM") or user or "porygon@localhost"
    msg = EmailMessage()
    msg["Subject"], msg["From"] = f"[Porygon] {subject}", sender
    msg["To"] = os.environ["ALERT_TO"]
    msg.set_content(body)
    try:
        ctx = ssl.create_default_context()
        if port == 465:
            s = smtplib.SMTP_SSL(host, port, timeout=30, context=ctx)
        else:
            s = smtplib.SMTP(host, port, timeout=30)
            s.starttls(context=ctx)
        with s:
            if user:
                s.login(user, pw)
            s.send_message(msg)
        return True
    except (smtplib.SMTPException, OSError) as exc:  # the crawler must never fail because of the mail
        log.error("alert mail could not be sent: %s", type(exc).__name__)
        return False


def send_test_mail() -> int:
    """`crawler.py --test-mail`: exit code 0 = sent, 1 = not configured or failed."""
    if not configured():
        print("not configured: set SMTP_HOST and ALERT_TO (and the other SMTP_* values) in .env.crawler")
        return 1
    ok = _send("Test mail", "This is a test of the Porygon alert mail. Nothing is wrong.")
    print("test mail sent" if ok else "test mail FAILED (see the log lines above; no password is logged)")
    return 0 if ok else 1


def notify(subject: str, body: str) -> bool:
    """One-off information mail without state (e.g. robots.txt changed)."""
    return _send(subject, body)


def raise_alert(con: sqlite3.Connection, key: str, note: str, stats: dict,
                subject: str | None = None, body: str | None = None) -> None:
    """Problem: mail on the first occurrence and then at most every REPEAT_HOURS."""
    now = time.time()
    row = con.execute("SELECT last_sent FROM alerts WHERE source=? AND resolved=0", (key,)).fetchone()
    if row and now - row["last_sent"] < REPEAT_HOURS * 3600:
        return
    if body is None:
        body = (
            f"Source: {key}\nProblem: {note}\n"
            f"Documents listed: {stats.get('listed')}, fetched: {stats.get('fetched')}, "
            f"unchanged: {stats.get('unchanged')}, failed: {stats.get('failed')}\n\n"
            "The index of this source was not purged and keeps its last good state, but it may be outdated.\n"
            "Check the crawler log (docker compose logs crawler) and the source website."
        )
    sent = _send(subject or f"Problem with source {key}", body)
    con.execute(
        "INSERT INTO alerts(source, first_sent, last_sent, note, resolved) VALUES (?,?,?,?,0) "
        "ON CONFLICT(source) DO UPDATE SET last_sent=excluded.last_sent, note=excluded.note, resolved=0, "
        "first_sent=CASE WHEN alerts.resolved=1 THEN excluded.first_sent ELSE alerts.first_sent END",
        (key, now, now if sent or not configured() else 0, note[:300]),
    )
    con.commit()


def resolve(con: sqlite3.Connection, key: str, stats: dict, quiet: bool = False) -> None:
    """Fine again: one recovery mail if an alert was open (quiet: only close the state)."""
    row = con.execute("SELECT first_sent FROM alerts WHERE source=? AND resolved=0", (key,)).fetchone()
    if not row:
        return
    if not quiet:
        _send(
            f"Source {key} works again",
            f"Source: {key}\nThe last run was successful (listed: {stats.get('listed')}, "
            f"fetched: {stats.get('fetched')}, failed: {stats.get('failed')}).",
        )
    con.execute("UPDATE alerts SET resolved=1, last_sent=? WHERE source=?", (time.time(), key))
    con.commit()
