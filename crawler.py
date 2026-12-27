"""Weekly crawler: builds the full-text index (SQLite) used by search_documents.

    python crawler.py --once [--sources elcom,baurecht,vse] [--limit N]
    python crawler.py --loop          # long-running: runs when a source is older than 7 days

Load is kept low on purpose: one request at a time, a pause (default 3 s plus jitter) between
requests, conditional requests (ETag / Last-Modified, unchanged files are not downloaded again),
robots.txt is honoured, the run aborts after 5 consecutive failures or on HTTP 429.
Config (env): PORYGON_DB, CRAWL_SOURCES, CRAWL_DELAY, CRAWL_INTERVAL_DAYS, CRAWL_HOUR, CRAWL_WEEKDAY,
VSE_USER, VSE_PASSWORD (never logged), SMTP_* / ALERT_* (see alert.py), CRAWL_MIN_LISTED_RATIO.
A run counts as failed (and an alert mail is sent) when nothing is listed, the listing collapses below
50 % of the last good run (the index is then not purged) or more than half of the documents fail.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import logging
import os
import random
import sqlite3
import sys
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional
from urllib.parse import urljoin, urlparse

import httpx

import alert
import ocr
import robots
import sites
import server  # listings, URL allowlist and text extraction are shared with the server
import store
import vse

log = logging.getLogger("porygon.crawler")

DELAY = float(os.environ.get("CRAWL_DELAY", "3.0"))
INTERVAL_DAYS = float(os.environ.get("CRAWL_INTERVAL_DAYS", "7"))
CRAWL_HOUR = int(os.environ.get("CRAWL_HOUR", "3"))
# optional fixed weekday for the weekly run: 0=Monday ... 6=Sunday (empty = any day)
CRAWL_WEEKDAY = int(os.environ["CRAWL_WEEKDAY"]) if os.environ.get("CRAWL_WEEKDAY", "").strip() else None
MAX_CONSECUTIVE_FAILURES = 5
# a run counts as failed when fewer than this share of the last good run's documents is listed,
# or when more than MAX_FAILED_RATIO of the listed documents could not be fetched (block, robots, 4xx)
MIN_LISTED_RATIO = float(os.environ.get("CRAWL_MIN_LISTED_RATIO", "0.5"))
# Largest document the crawler fetches (the MCP server keeps its own, smaller limit for live fetches). Two Graubuenden
# guidelines are 50 and 80 MB; the crawler container has 768 MB, so 100 MB leaves room for parsing.
CRAWL_MAX_PDF_BYTES = int(float(os.environ.get("CRAWL_MAX_PDF_MB", "100")) * 1024 * 1024)
MAX_FAILED_RATIO = 0.5
MIN_LISTED_FOR_RATIO = 10  # below this many documents the ratios are not meaningful
OCR_ENABLED = ocr.available()  # only true in the crawler image (Tesseract installed)
ROBOTS_AGENT = "porygon-elcom-mcp"  # product token matched against the User-agent lines of robots.txt
UA = "porygon-elcom-mcp/1.0 (weekly index, low rate; +https://github.com/CodeyLawyer/Porygon)"


class Abort(Exception):
    pass


class RobotsChanged(Abort):
    """robots.txt differs from the acknowledged state: no requests until `crawler.py --ack-robots`."""


class Blocked(Exception):
    """HTTP 200, but the body is a captcha / block page instead of the expected content."""


# heuristic: short HTML answers that contain one of these phrases are block pages, not documents
BLOCK_MARKERS = (
    "captcha", "access denied", "request blocked", "are you a robot", "unusual traffic",
    "attention required! | cloudflare", "just a moment...", "checking your browser",
)


def blocked_page(body: bytes) -> bool:
    if not body or body[:5] == b"%PDF-" or len(body) > 30000:
        return False
    low = body.decode("utf-8", "replace").lower()
    return any(m in low for m in BLOCK_MARKERS)


@dataclass
class Target:
    id: str
    category: str
    title: str
    url: str
    date: str = ""
    page: bool = False  # HTML page that is always fetched in full; its PDF links are followed
    follow_pdfs: bool = False
    site: str = ""  # site key (for ids and categories of discovered PDFs)


def check_site_url(url: str) -> str:
    """Hosts of the approved sources: the server allowlist plus the sites handled in sites.py."""
    from urllib.parse import urlparse as _u

    p = _u(url)
    if p.scheme != "https" or p.port not in (None, 443) or (
        p.hostname not in server.ALLOWED_FETCH_HOSTS and p.hostname not in sites.EXTRA_HOSTS
    ):
        raise server.UrlNotAllowed(f"URL not allowed: {url}")
    return url


class Polite:
    """HTTP client wrapper: pause between requests, robots.txt (RFC 9309), redirect checks, conditional GET."""

    def __init__(self, client: httpx.AsyncClient, url_check: Callable[[str], str], honour_robots=True,
                 robots_ack: dict[str, str] | None = None):
        self.client, self.url_check, self.honour_robots = client, url_check, honour_robots
        self._last = 0.0
        self._robots: dict[str, Optional[robots.Robots]] = {}
        self.robots_ack = robots_ack  # host -> acknowledged state; None = no gate (tests, tools)
        self.robots_state: dict[str, str] = {}  # host -> hash of robots.txt (or status:NNN) seen in this run

    async def pause(self) -> None:
        wait = self._last + DELAY + random.uniform(0, DELAY / 2) - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        self._last = time.monotonic()

    async def allowed(self, url: str) -> bool:
        if not self.honour_robots:
            return True
        host = urlparse(url).hostname or ""
        if host not in self._robots:
            rp: Optional[robots.Robots]
            try:
                await self.pause()
                r = await self.client.get(f"https://{host}/robots.txt")
                if r.status_code == 200:
                    rp = robots.Robots(r.text, ROBOTS_AGENT)
                    state = hashlib.sha256(r.content).hexdigest()
                elif r.status_code >= 500:
                    # RFC 9309: server error = assume everything is disallowed
                    log.warning("%s: robots.txt HTTP %s, treated as disallow-all", host, r.status_code)
                    rp, state = robots.Robots.deny_everything(), f"status:{r.status_code}"
                else:
                    rp, state = None, f"status:{r.status_code}"  # no robots.txt (4xx): nothing is restricted
            except httpx.HTTPError as exc:
                log.warning("%s: robots.txt not reachable (%s), treated as disallow-all", host, type(exc).__name__)
                rp, state = robots.Robots.deny_everything(), "unreachable"
            self._robots[host] = rp
            if not state.startswith("status:5") and state != "unreachable":  # transient states are not compared
                self.robots_state[host] = state
                known = (self.robots_ack or {}).get(host)
                if self.robots_ack is not None and known is not None and known != state:
                    raise RobotsChanged(
                        f"robots.txt of {host} changed since it was acknowledged: no requests until "
                        "`docker compose exec crawler python crawler.py --ack-robots` (check the new rules first)"
                    )
        rp = self._robots[host]
        return rp is None or rp.allowed(url)

    async def get(self, url: str, etag: str | None, last_modified: str | None, max_bytes: int):
        """Returns (status, body|None, etag, last_modified); 304 -> body None."""
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        for _ in range(5):
            self.url_check(url)
            await server.assert_public_host(urlparse(url).hostname)
            await self.pause()
            async with self.client.stream("GET", url, headers=headers) as resp:
                if resp.status_code == 304:  # checked first: httpx reports 304 as is_redirect
                    return 304, None, etag, last_modified
                if resp.is_redirect:
                    url = urljoin(url, resp.headers.get("location", ""))
                    continue
                if resp.status_code == 429:
                    raise Abort("HTTP 429 (rate limited), stopping this run")
                resp.raise_for_status()
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf += chunk
                    if len(buf) > max_bytes:
                        raise ValueError("document exceeds size limit")
                return 200, bytes(buf), resp.headers.get("etag"), resp.headers.get("last-modified")
        raise ValueError("too many redirects")


# ------------------------------------------------------------------ targets


async def elcom_targets() -> list[Target]:
    out: list[Target] = []
    for d in await server.load_listing():
        out.append(Target(f"elcom:{d.id}", "Weisung", f"{d.number} {d.title}", d.url, d.date))
    for d in await server.load_mitteilungen():
        out.append(Target(f"elcom:{d.id}", "Mitteilung", d.title, d.url, d.date))
    for d in await server.load_berichte():
        if d.category != "Marktberichte":  # 300+ weekly market reports are not indexed
            out.append(Target(f"elcom:{d.id}", d.category, d.title, d.url, d.date))
    for kind in ("stellungnahmen", "veranstaltungen", "verfuegungen", "medienmitteilungen"):
        for d in await server.load_collection(kind):
            out.append(Target(f"elcom:{d.id}", d.category, d.title, d.url, d.date))
    seen, uniq = set(), []
    for t in out:
        if t.id not in seen:
            seen.add(t.id)
            uniq.append(t)
    return uniq


async def fach_targets(kinds: list[str], prefix: str) -> list[Target]:
    out = []
    for kind in kinds:
        for d in await server.load_collection(kind):
            out.append(Target(f"{prefix}:{d.id}", d.category, d.title, d.url, d.date or (str(d.year) if d.year else "")))
    return out


FACH_SOURCES = {  # crawler source -> ElCom-independent kinds loaded through the server listings
    "esti": ["esti-weisungen", "esti-mitteilungen"],
    "bfe": ["bfe"],
    "swissgrid": ["swissgrid"],
}


async def site_targets(site: sites.Site, polite: "Polite") -> list[Target]:
    """Pages from the sitemap(s) and/or PDF lists of one site (see sites.py)."""
    out: list[Target] = []
    for sm in site.sitemaps:
        queue = [sm]
        while queue:
            url = queue.pop(0)
            if not await polite.allowed(url):
                continue
            _, body, _, _ = await polite.get(url, None, None, 20 * 1024 * 1024)
            if blocked_page(body):
                raise Blocked(f"block or captcha page instead of the sitemap of {site.key}")
            xml = body.decode("utf-8", "replace")
            queue += sites.sitemap_children(xml)
            for page in sites.select_pages(site, xml):
                slug = page.rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
                out.append(Target(sites.doc_id(site.key, page), site.label, slug, page,
                                  page=site.pdfs, follow_pdfs=site.pdfs, site=site.key))
    for category, page_url in site.pdf_pages:
        if not await polite.allowed(page_url):
            continue
        _, body, _, _ = await polite.get(page_url, None, None, 20 * 1024 * 1024)
        if blocked_page(body):
            raise Blocked(f"block or captcha page instead of the document list of {site.key}")
        for title, url in sites.pdf_links(body.decode("utf-8", "replace"), page_url):
            try:
                check_site_url(url)
            except ValueError:
                continue
            out.append(Target(sites.doc_id(site.key, url), f"{site.label} · {category}", title, url))
    seen, uniq = set(), []
    for t in out:
        if t.id not in seen:
            seen.add(t.id)
            uniq.append(t)
    return uniq[: site.max_pages + 500]


async def baurecht_targets() -> list[Target]:
    return [Target(d.id, d.category, d.title, d.url, d.date) for d in await server.load_baukommentare()]


# ------------------------------------------------------------------ crawl


async def crawl_source(
    con: sqlite3.Connection, source: str, targets: list[Target], http: Polite,
    max_bytes: int = CRAWL_MAX_PDF_BYTES, limit: int | None = None, prev_listed: int | None = None,
) -> dict:
    stats = {"listed": len(targets), "fetched": 0, "unchanged": 0, "failed": 0}
    now = time.time()
    targets = list(targets[:limit] if limit else targets)
    purged = store.purged_ids(con)  # erased on request: never fetch again (see scripts/hide.py)
    targets = [t for t in targets if t.id not in purged]
    queued = {t.id for t in targets} | purged
    consecutive = 0
    idx = 0
    while idx < len(targets):
        t = targets[idx]
        idx += 1
        row = con.execute(
            "SELECT etag, last_modified, content_hash, length(text) AS n, ocr FROM docs WHERE id=?", (t.id,)
        ).fetchone()
        try:
            if not await http.allowed(t.url):
                log.warning("robots.txt disallows %s, skipped", t.url)
                stats["failed"] += 1
                store.record_doc_failure(con, t.id, source, t.url, "robots.txt", now)
                continue
            # an empty (scanned) document is fetched again once so that OCR can be tried
            use_cond = row is not None and bool(row["content_hash"]) and not t.page and (
                (row["n"] or 0) > 0 or row["ocr"] == 1 or not OCR_ENABLED
            )
            status, body, etag, lm = await http.get(
                t.url, row["etag"] if use_cond else None, row["last_modified"] if use_cond else None, max_bytes
            )
            if body is not None and blocked_page(body):
                raise Blocked("block or captcha page instead of the document")
            consecutive = 0
            if body is not None and t.follow_pdfs:
                html_text = body.decode("utf-8", "replace")
                for title, url in sites.pdf_links(html_text, t.url):
                    try:
                        check_site_url(url)
                    except ValueError:
                        continue
                    if not sites.wants_pdf(sites.SITES[t.site], title, url):
                        continue
                    pid = sites.doc_id(t.site, url)
                    if pid not in queued and not limit:
                        queued.add(pid)
                        targets.append(Target(pid, f"{t.category.split(' · ')[0]} · PDF", title, url))
                stats["listed"] = len(targets)
            if status == 304:
                con.execute("UPDATE docs SET seen_at=?, title=?, category=?, date=? WHERE id=?",
                            (now, t.title, t.category, t.date, t.id))
                stats["unchanged"] += 1
            else:
                digest = hashlib.sha256(body).hexdigest()
                retry_ocr = row is not None and OCR_ENABLED and (row["n"] or 0) == 0 and row["ocr"] == 0
                if row is not None and row["content_hash"] == digest and not retry_ocr:
                    con.execute("UPDATE docs SET seen_at=?, etag=?, last_modified=? WHERE id=?",
                                (now, etag, lm, t.id))
                    stats["unchanged"] += 1
                else:
                    ocr_used = 0
                    if t.page and body[:5] != b"%PDF-":
                        t.title = sites.page_title(body.decode("utf-8", "replace")) or t.title
                    try:
                        text = server.extract_text(body, t.url)
                    except RuntimeError as exc:
                        if "no extractable text" not in str(exc):
                            raise
                        text = ""  # scanned PDF: keep the title searchable
                        if OCR_ENABLED and body[:5] == b"%PDF-":
                            ocr_used = 1
                            log.info("OCR: %s", t.url)
                            text = await asyncio.to_thread(ocr.ocr_pdf, body)
                            stats["ocr"] = stats.get("ocr", 0) + 1
                    con.execute(
                        "INSERT INTO docs(id, source, category, title, url, date, text, etag, last_modified,"
                        " content_hash, fetched_at, seen_at, ocr, first_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(id) DO UPDATE SET source=excluded.source, category=excluded.category,"
                        " title=excluded.title, url=excluded.url, date=excluded.date, text=excluded.text,"
                        " etag=excluded.etag, last_modified=excluded.last_modified,"
                        " content_hash=excluded.content_hash, fetched_at=excluded.fetched_at,"
                        " seen_at=excluded.seen_at, ocr=excluded.ocr",
                        (t.id, source, t.category, t.title, t.url, t.date, text, etag, lm, digest, now, now, ocr_used, now),
                    )
                    stats["fetched"] += 1
            con.commit()
        except Abort:
            raise
        except httpx.HTTPStatusError as exc:
            con.execute("UPDATE docs SET seen_at=? WHERE id=?", (now, t.id))  # keep, do not purge
            # 4xx on a single file (moved, removed) is not a server problem; 5xx counts as failure streak
            stats["failed"] += 1
            store.record_doc_failure(con, t.id, source, t.url, f"HTTP {exc.response.status_code}", now)
            log.warning("%s: HTTP %s", t.url, exc.response.status_code)
            if exc.response.status_code >= 500 or exc.response.status_code == 403:
                consecutive += 1  # 403 in a row looks like a block, not like a removed file
        except Blocked as exc:
            con.execute("UPDATE docs SET seen_at=? WHERE id=?", (now, t.id))
            stats["failed"] += 1
            store.record_doc_failure(con, t.id, source, t.url, "block page", now)
            log.warning("%s: %s", t.url, exc)
            consecutive += 1  # several block pages in a row: stop, do not hammer the site
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            con.execute("UPDATE docs SET seen_at=? WHERE id=?", (now, t.id))
            stats["failed"] += 1
            store.record_doc_failure(con, t.id, source, t.url, type(exc).__name__, now)
            log.warning("%s: %s: %s", t.url, type(exc).__name__, exc)
            if isinstance(exc, httpx.HTTPError):
                consecutive += 1
        except Exception as exc:  # noqa: BLE001  e.g. a broken PDF: skip, keep the old text
            con.execute("UPDATE docs SET seen_at=? WHERE id=?", (now, t.id))
            stats["failed"] += 1
            store.record_doc_failure(con, t.id, source, t.url, "unreadable", now)
            log.warning("%s: unreadable (%s: %s)", t.url, type(exc).__name__, exc)
        if consecutive >= MAX_CONSECUTIVE_FAILURES:
            raise Abort(f"{MAX_CONSECUTIVE_FAILURES} consecutive failures, stopping this run")
    if not limit and stats["listed"] and prev_listed and stats["listed"] < prev_listed * MIN_LISTED_RATIO:
        # the listing collapsed compared with the last good run: probably a layout change or a block,
        # so nothing is purged (evaluate() turns this into a failed run and an alert)
        stats["collapsed"] = True
        log.error("listing collapsed (%d, last good run %d): index not purged", stats["listed"], prev_listed)
    elif not limit and stats["listed"]:
        # documents no longer listed on the site disappear from the index
        # press releases are only listed for a few months on the site: keep the accumulated archive
        gone = con.execute(
            "DELETE FROM docs WHERE source=? AND seen_at<? AND category<>'Medienmitteilung'", (source, now)
        ).rowcount
        if gone:
            log.info("%s: removed %d documents no longer listed", source, gone)
        con.commit()
    if not limit:
        store.clear_healed_failures(con, source, now)  # documents that did not fail again are healed or gone
        con.commit()
    return stats


async def run_source(con: sqlite3.Connection, source: str, limit: int | None) -> None:
    started = time.time()
    log.info("== source %s", source)
    note, ok, stats = "", 0, {"listed": 0, "fetched": 0, "unchanged": 0, "failed": 0}
    prev = store.last_run(con, source)
    prev_listed = prev["listed"] if prev else None
    polite: Polite | None = None  # kept for the robots.txt check after the run
    try:
        if source in ("elcom", "baurecht") or source in FACH_SOURCES:
            if source == "elcom":
                targets = await elcom_targets()
            elif source == "baurecht":
                targets = await baurecht_targets()
            else:
                targets = await fach_targets(FACH_SOURCES[source], source)
            async with httpx.AsyncClient(timeout=60, follow_redirects=False, headers={"User-Agent": UA}) as c:
                polite = Polite(c, server._check_url, robots_ack=store.robots_acked(con))
                stats = await crawl_source(con, source, targets, polite, limit=limit, prev_listed=prev_listed)
        elif source in sites.SITES:
            async with httpx.AsyncClient(timeout=60, follow_redirects=False, headers={"User-Agent": UA}) as c:
                polite = Polite(c, check_site_url, robots_ack=store.robots_acked(con))
                targets = await site_targets(sites.SITES[source], polite)
                log.info("%s: %d targets selected", source, len(targets))
                stats = await crawl_source(con, source, targets, polite, limit=limit, prev_listed=prev_listed)
        elif source == "vse":
            user, pw = os.environ.get("VSE_USER", ""), os.environ.get("VSE_PASSWORD", "")
            if not user or not pw:
                log.info("vse: VSE_USER / VSE_PASSWORD not set, skipped")
                return
            log.warning("vse: access to VSE member documents is only permitted in agreement with the VSE")
            async with httpx.AsyncClient(
                timeout=60, follow_redirects=True, headers={"User-Agent": UA}
            ) as c:
                await vse.login(c, user, pw)
                polite = Polite(c, vse.check_vse_url, honour_robots=True, robots_ack=store.robots_acked(con))
                items = await vse.list_documents(c, polite.pause, limit=limit)
                if not items:
                    raise RuntimeError("VSE listing is empty (login not effective or page layout changed)")
                pdfs = [i for i in items if urlparse(i.url).path.lower().endswith(".pdf")]
                log.info("vse: %d documents listed, %d PDFs (other types such as zip/xlsx are skipped)",
                         len(items), len(pdfs))
                targets = [Target(i.id, i.category + (" (Mitglieder)" if i.members_only else ""),
                                  i.title, i.url, i.date) for i in pdfs]
                # follow_redirects=True is needed for the login only; files are fetched via Polite
                c.follow_redirects = False
                stats = await crawl_source(con, "vse", targets, polite, limit=limit, prev_listed=prev_listed)
        else:
            raise ValueError(f"unknown source {source}")
        problem = evaluate(stats, prev_listed, limit)
        if limit:
            note = "test run (--limit)"  # test runs must not count as a complete weekly run
        elif problem:
            note = problem
            log.error("%s: %s", source, note)
        else:
            ok = 1
    except Abort as exc:
        note = str(exc)
        log.error("%s: %s", source, note)
    except Exception as exc:  # noqa: BLE001
        note = f"{type(exc).__name__}: {exc}"
        log.error("%s failed: %s", source, note)
    con.execute(
        "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
        (source, started, time.time(), ok, stats["listed"], stats["fetched"], stats["unchanged"],
         stats["failed"], note),
    )
    con.commit()
    log.info("%s done: %s ok=%s %s", source, stats, ok, note)
    try:  # alerting must never break the crawler
        if polite is not None:
            check_robots(con, polite)
        if not limit:
            if ok:
                alert.resolve(con, source, stats)
                degraded_check(con, source, stats)
            else:
                alert.raise_alert(con, source, note or "run failed", stats)
    except Exception as exc:  # noqa: BLE001
        log.error("alerting failed: %s", type(exc).__name__)


def check_robots(con: sqlite3.Connection, polite: Polite) -> None:
    """A host seen for the first time is acknowledged automatically; a changed robots.txt has already stopped
    the run (RobotsChanged) and stays unacknowledged until `--ack-robots`."""
    known = store.robots_acked(con)
    for host, state in polite.robots_state.items():
        if host not in known:
            con.execute("INSERT INTO robots(host, hash, changed) VALUES (?,?,?)", (host, state, time.time()))
    con.commit()


async def ack_robots() -> int:
    """`--ack-robots`: fetch robots.txt of every known host, store the current state and say what changed.
    Only robots.txt is requested, nothing else. Read the new rules first (the crawler honours them)."""
    con = store.connect_rw()
    hosts = sorted(store.robots_acked(con))
    if not hosts:
        print("no hosts known yet (the first crawl acknowledges each host automatically)")
        return 0
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, headers={"User-Agent": UA}) as c:
        for host in hosts:
            try:
                r = await c.get(f"https://{host}/robots.txt")
            except httpx.HTTPError as exc:
                print(f"{host}: not reachable ({type(exc).__name__}), nothing stored")
                continue
            state = hashlib.sha256(r.content).hexdigest() if r.status_code == 200 else f"status:{r.status_code}"
            if r.status_code >= 500:
                print(f"{host}: HTTP {r.status_code}, nothing stored")
                continue
            old = store.robots_acked(con).get(host)
            con.execute("UPDATE robots SET hash=?, changed=? WHERE host=?", (state, time.time(), host))
            con.commit()
            print(f"{host}: {'unchanged' if old == state else 'CHANGED, now acknowledged'}"
                  + (f"\n--- current robots.txt ---\n{r.text[:3000]}\n---" if old != state and r.status_code == 200 else ""))
    return 0


def degraded_check(con: sqlite3.Connection, source: str, stats: dict) -> None:
    """Single documents that fail run after run: one summary mail per week, status 'degraded', no failed run."""
    rows = store.persistent_failures(con, source)
    key = f"{source}#docs"
    if not rows:
        alert.resolve(con, key, stats, quiet=True)
        return
    lines = [f"- {r['url']} ({r['reason']}, {r['runs']} runs)" for r in rows[:15]]
    more = f"\n... and {len(rows) - 15} more" if len(rows) > 15 else ""
    alert.raise_alert(
        con, key, f"{len(rows)} documents keep failing", stats,
        subject=f"{len(rows)} defective documents in {source}",
        body=(f"Source {source}: {len(rows)} documents failed in at least 3 runs in a row. The source itself "
              "works (status: degraded). These documents keep their old text or are missing:\n\n"
              + "\n".join(lines) + more),
    )


def evaluate(stats: dict, prev_listed: int | None, limit: int | None) -> str:
    """Empty string = run is fine, otherwise the reason why it must not count as a successful run."""
    if limit:
        return ""
    listed, failed = stats["listed"], stats["failed"]
    if listed == 0:
        return "no documents listed (page layout changed, blocked or unreachable?)"
    if stats.get("collapsed"):
        return f"listing collapsed to {listed} documents (last good run: {prev_listed}); index not purged"
    if listed >= MIN_LISTED_FOR_RATIO and failed / listed > MAX_FAILED_RATIO:
        return f"{failed} of {listed} documents could not be fetched (blocked, robots.txt or layout changed?)"
    return ""


def due(con: sqlite3.Connection, source: str) -> bool:
    last = store.last_run(con, source)
    # with a fixed weekday the previous run may have ended a few hours later in the day: allow slack
    min_days = INTERVAL_DAYS - 2 if CRAWL_WEEKDAY is not None else INTERVAL_DAYS
    return last is None or time.time() - last["finished"] > min_days * 86400


RETRY_BASE_HOURS = float(os.environ.get("CRAWL_RETRY_HOURS", "24"))


def windows_at(now: float) -> tuple[bool, bool]:
    """(weekly window open, retry window open) at a point in time."""
    lt = time.localtime(now)
    in_hour = lt.tm_hour == CRAWL_HOUR
    return in_hour and (CRAWL_WEEKDAY is None or lt.tm_wday == CRAWL_WEEKDAY), in_hour


def should_run(con: sqlite3.Connection, source: str, now: float | None = None,
               windows: tuple[bool, bool] | None = None) -> bool:
    """Weekly schedule, and a backoff after failures (24 h, 48 h, then 96 h) so that a blocked or
    changed site is not asked every 20 minutes.

    `windows` is decided once at the start of a pass of the loop: a long run (ElCom takes hours) must not
    close the window for the sources that come after it in the same pass."""
    now = now or time.time()
    weekly, retry = windows if windows is not None else windows_at(now)
    fails, last_attempt = store.failure_streak(con, source)
    if fails == 0 and store.last_run(con, source) is None:
        return True  # source never ran: start immediately
    if fails:
        wait = RETRY_BASE_HOURS * 3600 * 2 ** (min(fails, 3) - 1)
        return retry and now - last_attempt > wait - 2 * 3600  # 2 h slack: runs end later than they start
    return weekly and due(con, source)


class LockBusy(Exception):
    """Another crawler process is running on this database."""


@contextlib.contextmanager
def crawl_lock(path: str | None = None):
    """Exclusive, non-blocking lock around a crawl (also between containers that share the data volume),
    so that a manual run and the loop, or two loops, never write at the same time."""
    path = path or os.path.join(os.path.dirname(os.path.abspath(store.DB_PATH)), "crawler.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    f = open(path, "a+")
    try:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise LockBusy(path) from None
        yield
    finally:
        f.close()  # closing the file releases the lock


async def loop(sources: list[str]) -> None:
    con = store.connect_rw()
    while True:
        windows = windows_at(time.time())  # fixed for the whole pass over all sources
        for s in sources:
            if should_run(con, s, windows=windows):
                try:
                    with crawl_lock():
                        await run_source(con, s, None)
                except LockBusy:
                    log.warning("another crawler is running (lock), pass skipped; next try in 20 minutes")
                    break
        await asyncio.sleep(20 * 60)


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--sources", default=os.environ.get("CRAWL_SOURCES", "elcom,baurecht,esti,bfe,swissgrid,pronovo,edoeb,bacs,bakom,endk,energieschweiz,"
                                                                      "preisueberwacher,metas,bkb,kbob,bafu,comcom,weko,vse"))
    ap.add_argument("--limit", type=int, default=None, help="only the first N documents per source (test)")
    ap.add_argument("--ack-robots", action="store_true", help="acknowledge the current robots.txt of all known hosts")
    ap.add_argument("--test-mail", action="store_true", help="send a test alert mail and exit")
    a = ap.parse_args()
    sources = [s.strip() for s in a.sources.split(",") if s.strip()]
    if a.test_mail:
        raise SystemExit(alert.send_test_mail())
    if a.ack_robots:
        raise SystemExit(asyncio.run(ack_robots()))
    if a.loop:
        asyncio.run(loop(sources))
    else:
        con = store.connect_rw()
        try:
            with crawl_lock():
                for s in sources:
                    asyncio.run(run_source(con, s, a.limit))
        except LockBusy:
            print("another crawler is running on this database (lock); try again later", file=sys.stderr)
            raise SystemExit(1)


if __name__ == "__main__":
    main()
