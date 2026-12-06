"""E-mail alerts of the crawler (SMTP, configuration only through environment variables).

    SMTP_HOST, SMTP_PORT (default 587), SMTP_USER, SMTP_PASSWORD, SMTP_STARTTLS (default 1; 0 = plain/SSL port 465)
    ALERT_FROM, ALERT_TO (comma separated)

Without SMTP_HOST / ALERT_TO no mail is sent; the alert is only logged. Nothing is hard-coded and the password
is never logged. Mails contain only the source name, the kind of problem and counts (no document content).

State lives in the table `alerts` (one row per source): an open alert is repeated at most every
ALERT_REPEAT_HOURS (default 20); when the source runs fine again, one recovery mail is sent.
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


def configured() -> bool:
    return bool(os.environ.get("SMTP_HOST") and os.environ.get("ALERT_TO"))


def _send(subject: str, body: str) -> bool:
    if not configured():
        log.warning("ALERT (no SMTP configured, not sent): %s | %s", subject, body.replace("\n", " "))
        return False
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user, pw = os.environ.get("SMTP_USER", ""), os.environ.get("SMTP_PASSWORD", "")
    sender = os.environ.get("ALERT_FROM") or user or "porygon@localhost"
    msg = EmailMessage()
    msg["Subject"], msg["From"] = f"[Porygon] {subject}", sender
    msg["To"] = os.environ["ALERT_TO"]
    msg.set_content(body)
    try:
        ctx = ssl.create_default_context()
        if os.environ.get("SMTP_STARTTLS", "1") == "0":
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


def raise_alert(con: sqlite3.Connection, source: str, note: str, stats: dict) -> None:
    """Problem with a source: mail on the first occurrence and then at most every REPEAT_HOURS."""
    now = time.time()
    row = con.execute("SELECT last_sent FROM alerts WHERE source=? AND resolved=0", (source,)).fetchone()
    if row and now - row["last_sent"] < REPEAT_HOURS * 3600:
        return
    body = (
        f"Source: {source}\nProblem: {note}\n"
        f"Documents listed: {stats.get('listed')}, fetched: {stats.get('fetched')}, "
        f"unchanged: {stats.get('unchanged')}, failed: {stats.get('failed')}\n\n"
        "The index of this source was not purged and keeps its last good state, but it may be outdated.\n"
        "Check the crawler log (docker compose logs crawler) and the source website."
    )
    sent = _send(f"Problem with source {source}", body)
    con.execute(
        "INSERT INTO alerts(source, first_sent, last_sent, note, resolved) VALUES (?,?,?,?,0) "
        "ON CONFLICT(source) DO UPDATE SET last_sent=excluded.last_sent, note=excluded.note, resolved=0, "
        "first_sent=CASE WHEN alerts.resolved=1 THEN excluded.first_sent ELSE alerts.first_sent END",
        (source, now, now if sent or not configured() else 0, note[:300]),
    )
    con.commit()


def resolve(con: sqlite3.Connection, source: str, stats: dict) -> None:
    """Source ran fine again: one recovery mail if an alert was open."""
    row = con.execute("SELECT first_sent FROM alerts WHERE source=? AND resolved=0", (source,)).fetchone()
    if not row:
        return
    _send(
        f"Source {source} works again",
        f"Source: {source}\nThe last run was successful (listed: {stats.get('listed')}, "
        f"fetched: {stats.get('fetched')}, failed: {stats.get('failed')}).",
    )
    con.execute("UPDATE alerts SET resolved=1, last_sent=? WHERE source=?", (time.time(), source))
    con.commit()
