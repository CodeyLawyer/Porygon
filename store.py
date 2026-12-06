"""SQLite full-text store shared by the weekly crawler (writer) and the server (read-only)."""

from __future__ import annotations

import os
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Iterable, Optional

DB_PATH = os.environ.get("PORYGON_DB", "data/porygon.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,          -- 'elcom' | 'baurecht' | 'vse'
    category TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    date TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    etag TEXT, last_modified TEXT,
    content_hash TEXT,
    fetched_at REAL NOT NULL,
    seen_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS docs_source ON docs(source);
CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
    title, category, text, content='docs', content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS docs_ai AFTER INSERT ON docs BEGIN
    INSERT INTO docs_fts(rowid, title, category, text) VALUES (new.rowid, new.title, new.category, new.text);
END;
CREATE TRIGGER IF NOT EXISTS docs_ad AFTER DELETE ON docs BEGIN
    INSERT INTO docs_fts(docs_fts, rowid, title, category, text) VALUES ('delete', old.rowid, old.title, old.category, old.text);
END;
CREATE TRIGGER IF NOT EXISTS docs_au AFTER UPDATE ON docs BEGIN
    INSERT INTO docs_fts(docs_fts, rowid, title, category, text) VALUES ('delete', old.rowid, old.title, old.category, old.text);
    INSERT INTO docs_fts(rowid, title, category, text) VALUES (new.rowid, new.title, new.category, new.text);
END;
CREATE TABLE IF NOT EXISTS runs (
    source TEXT NOT NULL, started REAL NOT NULL, finished REAL,
    ok INTEGER, listed INTEGER, fetched INTEGER, unchanged INTEGER, failed INTEGER, note TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
    source TEXT PRIMARY KEY, first_sent REAL, last_sent REAL, note TEXT, resolved INTEGER NOT NULL DEFAULT 0
);
-- documents that failed in the last run(s); a document that works again (or is no longer listed) disappears
CREATE TABLE IF NOT EXISTS doc_failures (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, url TEXT NOT NULL, reason TEXT,
    first_failed REAL NOT NULL, last_failed REAL NOT NULL, runs INTEGER NOT NULL DEFAULT 1
);
-- hash of robots.txt per host, to notice changes
CREATE TABLE IF NOT EXISTS robots (host TEXT PRIMARY KEY, hash TEXT NOT NULL, changed REAL NOT NULL);
-- hidden documents: stay in the index (and are crawled), but never appear in tool answers
CREATE TABLE IF NOT EXISTS hidden (id TEXT PRIMARY KEY, reason TEXT, at REAL NOT NULL);
-- erased documents: tombstone so that the crawler does not fetch them again (no text is kept)
CREATE TABLE IF NOT EXISTS purged (id TEXT PRIMARY KEY, at REAL NOT NULL);
"""

TEST_RUN_NOTE = "test run (--limit)"


def connect_rw(path: str = DB_PATH) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(docs)")}
    if "ocr" not in cols:  # 1 = OCR was attempted for this document
        con.execute("ALTER TABLE docs ADD COLUMN ocr INTEGER NOT NULL DEFAULT 0")
        con.commit()
    if "first_seen" not in cols:  # when the document first entered the index (for "what is new")
        con.execute("ALTER TABLE docs ADD COLUMN first_seen REAL")
        con.execute("UPDATE docs SET first_seen = fetched_at WHERE first_seen IS NULL")  # approximation
        con.commit()
    return con


def connect_ro(path: str = DB_PATH) -> Optional[sqlite3.Connection]:
    if not os.path.exists(path):
        return None
    con = sqlite3.connect(f"file:{os.path.abspath(path).replace(os.sep, '/')}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


@dataclass
class Hit:
    id: str
    source: str
    category: str
    title: str
    url: str
    date: str
    snippet: str


def not_hidden(con: sqlite3.Connection, alias: str = "d") -> str:
    """SQL condition that excludes hidden documents; empty if the table does not exist yet
    (database written by an older crawler version)."""
    ok = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hidden'").fetchone()
    return f" AND NOT EXISTS (SELECT 1 FROM hidden h WHERE h.id = {alias}.id)" if ok else ""


def fts_query(q: str) -> str:
    """Turn free text into a safe FTS5 query: every word as prefix term, AND-combined."""
    words = re.findall(r"\w+", q, re.UNICODE)
    return " ".join(f'"{w}"*' for w in words[:12])


def search(
    con: sqlite3.Connection, query: str, sources: Iterable[str], category: Optional[str] = None,
    limit: int = 10,
) -> list[Hit]:
    fq = fts_query(query)
    if not fq:
        return []
    src = list(sources)
    if not src:
        return []
    marks = ",".join("?" * len(src))
    sql = (
        "SELECT d.id, d.source, d.category, d.title, d.url, d.date, "
        "snippet(docs_fts, 2, '[', ']', ' ... ', 24) AS snip "
        "FROM docs_fts JOIN docs d ON d.rowid = docs_fts.rowid "
        f"WHERE docs_fts MATCH ? AND d.source IN ({marks}){not_hidden(con, 'd')} "
    )
    args: list = [fq, *src]
    if category:
        sql += "AND lower(d.category) LIKE ? "
        args.append(f"%{category.lower()}%")
    sql += "ORDER BY bm25(docs_fts, 8.0, 2.0, 1.0) LIMIT ?"
    args.append(max(1, min(limit, 30)))
    return [Hit(*r) for r in con.execute(sql, args)]


BASELINE_WINDOW = 86400  # documents first indexed within 1 day of a source's first crawl are "baseline"
CHANGED_AFTER = 3600  # fetched this much later than first_seen = content changed


def recent(
    con: sqlite3.Connection, sources: Iterable[str], since: float, category: Optional[str] = None,
    limit: int = 40,
) -> tuple[list[dict], list[str]]:
    """New or changed documents since `since` (newest first) and the sources whose first
    crawl falls into the window (their documents are baseline, not news)."""
    src = list(sources)
    if not src:
        return [], []
    marks = ",".join("?" * len(src))
    base = {
        r[0]: r[1] + BASELINE_WINDOW
        for r in con.execute(
            f"SELECT source, MIN(first_seen) FROM docs WHERE source IN ({marks}) GROUP BY source", src
        )
    }
    sql = (
        "SELECT id, source, category, title, url, date, first_seen, fetched_at FROM docs "
        f"WHERE source IN ({marks}) AND fetched_at >= ?{not_hidden(con, 'docs')} "
    )
    args: list = [*src, since]
    if category:
        sql += "AND lower(category) LIKE ? "
        args.append(f"%{category.lower()}%")
    sql += "ORDER BY fetched_at DESC"
    out: list[dict] = []
    new_sources: set[str] = set()
    for r in con.execute(sql, args):
        changed = r["fetched_at"] - r["first_seen"] > CHANGED_AFTER
        if not changed and r["first_seen"] <= base[r["source"]]:
            new_sources.add(r["source"])  # first crawl of this source: not news
            continue
        out.append({**dict(r), "kind": "geändert" if changed else "neu"})
        if len(out) >= limit:
            break
    return out, sorted(new_sources)


def last_run(con: sqlite3.Connection, source: str) -> Optional[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM runs WHERE source=? AND ok=1 ORDER BY finished DESC LIMIT 1", (source,)
    ).fetchone()


def robots_acked(con: sqlite3.Connection) -> dict[str, str]:
    """host -> acknowledged robots.txt state (hash or status:4xx)."""
    return {r[0]: r[1] for r in con.execute(
        "SELECT host, hash FROM robots WHERE hash NOT LIKE 'status:5%' AND hash<>'unreachable'")}


def purged_ids(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute("SELECT id FROM purged")}


def hide(con: sqlite3.Connection, ids: list[str], reason: str = "") -> int:
    """Hide documents by id (only ids that exist). Returns how many were hidden."""
    n = 0
    for i in ids:
        if con.execute("SELECT 1 FROM docs WHERE id=?", (i,)).fetchone():
            con.execute("INSERT OR REPLACE INTO hidden(id, reason, at) VALUES (?,?,?)", (i, reason[:200], time.time()))
            n += 1
    con.commit()
    return n


def unhide(con: sqlite3.Connection, ids: list[str]) -> int:
    n = sum(con.execute("DELETE FROM hidden WHERE id=?", (i,)).rowcount for i in ids)
    con.commit()
    return n


def source_ids(con: sqlite3.Connection, source: str) -> list[str]:
    return [r[0] for r in con.execute("SELECT id FROM docs WHERE source=?", (source,))]


def vacuum(con: sqlite3.Connection) -> None:
    """Final step of an erasure: merge the full-text index (otherwise the words stay in its segments),
    rewrite the file and truncate the WAL (freed pages are overwritten)."""
    con.commit()
    con.execute("INSERT INTO docs_fts(docs_fts) VALUES('optimize')")
    con.commit()
    con.execute("VACUUM")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def purge(con: sqlite3.Connection, ids: list[str]) -> int:
    """Erase documents from the index (text, full-text entries, failure records) and leave a tombstone so
    that the crawler does not fetch them again. Older backups still contain the text."""
    n, now = 0, time.time()
    for i in ids:
        n += con.execute("DELETE FROM docs WHERE id=?", (i,)).rowcount  # trigger removes the FTS entry
        con.execute("DELETE FROM hidden WHERE id=?", (i,))
        con.execute("DELETE FROM doc_failures WHERE id=?", (i,))
        con.execute("INSERT OR REPLACE INTO purged(id, at) VALUES (?,?)", (i, now))
    con.commit()
    vacuum(con)
    return n


def failure_streak(con: sqlite3.Connection, source: str) -> tuple[int, float]:
    """(number of failed runs since the last successful one, end of the latest attempt); test runs ignored."""
    ok = last_run(con, source)
    since = ok["finished"] if ok else 0
    row = con.execute(
        "SELECT COUNT(*) AS n, MAX(finished) AS last FROM runs "
        "WHERE source=? AND ok=0 AND finished>? AND COALESCE(note,'')<>?", (source, since, TEST_RUN_NOTE)
    ).fetchone()
    return row["n"], row["last"] or 0.0


def record_doc_failure(con: sqlite3.Connection, doc_id: str, source: str, url: str, reason: str, now: float) -> None:
    con.execute(
        "INSERT INTO doc_failures(id, source, url, reason, first_failed, last_failed, runs) VALUES (?,?,?,?,?,?,1) "
        "ON CONFLICT(id) DO UPDATE SET reason=excluded.reason, last_failed=excluded.last_failed, runs=runs+1",
        (doc_id, source, url, reason[:200], now, now),
    )


def clear_healed_failures(con: sqlite3.Connection, source: str, run_started: float) -> None:
    """Documents of this source that did not fail in the run that started at run_started are healed or gone."""
    con.execute("DELETE FROM doc_failures WHERE source=? AND last_failed<?", (source, run_started))


def persistent_failures(con: sqlite3.Connection, source: str, min_runs: int = 3) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT id, url, reason, runs FROM doc_failures WHERE source=? AND runs>=? ORDER BY runs DESC, url",
        (source, min_runs),
    ).fetchall()


def data_status(con: Optional[sqlite3.Connection], stale_days: float, now: Optional[float] = None) -> str:
    """One word for monitors: ok | degraded (single documents defective) | stale | failed | nodata."""
    if con is None:
        return "nodata"
    now = now or time.time()
    try:
        sources = [r[0] for r in con.execute(
            "SELECT DISTINCT source FROM runs WHERE COALESCE(note,'')<>?", (TEST_RUN_NOTE,))]
        if not sources:
            return "nodata"
        try:
            open_alerts = [r[0] for r in con.execute("SELECT source FROM alerts WHERE resolved=0")]
        except sqlite3.OperationalError:  # database written by an older crawler version
            open_alerts = []
        if any("#" not in a for a in open_alerts):
            return "failed"
        for s in sources:
            row = con.execute("SELECT MAX(finished) AS f FROM runs WHERE source=? AND ok=1", (s,)).fetchone()
            if not row["f"] or now - row["f"] > stale_days * 86400:
                return "stale"
        return "degraded" if open_alerts else "ok"
    except sqlite3.Error:
        return "nodata"


def fmt_time(ts: float) -> str:
    return time.strftime("%d.%m.%Y", time.localtime(ts))
