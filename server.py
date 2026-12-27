"""Porygon - ElCom documents MCP server.

Gives an AI agent (e.g. Microsoft Copilot Studio) access to public ElCom documents:
Weisungen, Mitteilungen and Berichte und Studien on https://www.elcom.admin.ch.

Tools:
  list_weisungen(year?, query?)            -> directives found on the page
  get_weisung(number, offset?, max_chars?) -> extracted PDF text, paged
  list_mitteilungen / get_mitteilung       -> communications (Mitteilungen)
  list_berichte / get_bericht              -> reports and studies (Berichte und Studien)
  list_dokumente(kind) / get_dokument(id)  -> Stellungnahmen, Newsletter, Veranstaltungen
  search_faq(query?, category?)            -> Haeufige Fragen (HTML Q&A pages)
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
import re
import socket
import sqlite3
import time
from collections import deque
from dataclasses import dataclass
from html import escape, unescape
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from mcp.server.transport_security import TransportSecuritySettings
from pypdf import PdfReader

import auth
import store
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse

log = logging.getLogger("porygon")


class JsonFormatter(logging.Formatter):
    """One JSON object per line (LOG_FORMAT=json): ts, level, logger, msg, and the exception type if there is one.
    The traceback text is left out on purpose: it can carry request data."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"), "level": record.levelname,
                 "logger": record.name, "msg": record.getMessage()}
        if record.exc_info and record.exc_info[0]:
            entry["exc_type"] = record.exc_info[0].__name__
        return json.dumps(entry, ensure_ascii=False)


def setup_logging() -> None:
    handler = logging.StreamHandler()
    if os.environ.get("LOG_FORMAT", "text").lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), handlers=[handler])


setup_logging()
logging.getLogger("pypdf").setLevel(logging.ERROR)  # noisy font warnings

# --------------------------------------------------------------------------- config

ELCOM_HOST = "www.elcom.admin.ch"
BASE_URL = f"https://{ELCOM_HOST}"
WEISUNGEN_PAGES = [
    p.strip()
    for p in os.environ.get("WEISUNGEN_PAGES", f"{BASE_URL}/de/weisungen").split(",")
    if p.strip()
]
MITTEILUNGEN_PAGES = [
    p.strip()
    for p in os.environ.get("MITTEILUNGEN_PAGES", f"{BASE_URL}/de/mitteilungen").split(",")
    if p.strip()
]
BERICHTE_PAGES = [
    (cat, f"{BASE_URL}/de/{slug}")
    for cat, slug in [
        ("Tätigkeitsberichte", "taetigkeitsberichte"),
        ("Versorgungssicherheit", "berichte-zur-versorgungssicherheit"),
        ("Marktüberwachung", "berichte-zur-marktueberwachung"),
        ("Marktberichte", "marktberichte"),
        ("Weitere Fachberichte", "weitere-fachberichte"),
        ("Weitere FAQ", "weitere-faq"),
    ]
]
# Further document collections, listed through list_dokumente(kind=...)
COLLECTIONS: dict[str, list[tuple[str, str]]] = {
    "stellungnahmen": [("Stellungnahmen", f"{BASE_URL}/de/stellungnahmen-zum-gesetzgebungsprozess")],
    "newsletter": [("Newsletter", f"{BASE_URL}/de/newsletter-de")],
    "veranstaltungen": [("Informationsveranstaltungen", f"{BASE_URL}/de/informationsveranstaltungen")],
    "verfuegungen": [("Verfügungen", f"{BASE_URL}/de/verfuegungen")],
}
MEDIEN_PAGE = f"{BASE_URL}/de/medienmitteilungen"  # only the newest entries are listed; see crawler
ESTI_BASE = "https://www.esti.admin.ch"
ESTI_WEISUNGEN = f"{ESTI_BASE}/de/dokumentation/esti-weisungen/esti-weisungen"
ESTI_MITT_YEAR = ESTI_BASE + "/de/dokumentation/esti-mitteilungen/{year}"
BFE_PUBDB = [  # (category, collection page); only electricity-related collections
    ("BFE · Smart Grids", "https://pubdb.bfe.admin.ch/de/sammlungen/smartgrids-index.html"),
    ("BFE · Anschlussbedingungen für Produzenten",
     "https://pubdb.bfe.admin.ch/de/sammlungen/themen-00612-00616-index.html"),
]
_SWG = "https://www.swissgrid.ch/de/home/customers/topics"
SWISSGRID_PAGES = [
    ("Systemdienstleistungen", f"{_SWG}/ancillary-services/as-documents.html"),
    ("Tarife", f"{_SWG}/tariffs.html"),
    ("Netzanschluss", f"{_SWG}/grid-connection.html"),
]
# FAQ pages with accordion (question/answer) content
FAQ_PAGES = [
    (cat, f"{BASE_URL}/de/{slug}")
    for cat, slug in [
        ("Grundversorgung", "faq-grundversorgung"),
        ("Smart Meter", "faq-smartmeter"),
        ("Stromtarife", "faq-stromtarife"),
        ("Sunshine-Regulierung", "faq-sunshine"),
    ]
] + [("BFE Herkunftsnachweis", "https://www.bfe.admin.ch/de/fragen-und-antworten-herkunftsnachweis")]
# Building-law commentaries of public authorities (see SOURCES.md for the approved list)
ZG_BOOK = "https://www.zg.ch/behoerden/baudirektion/direktionssekretariat/planungs-und-baugesetz-fragen-und-antworten-zur-anwendung"
LU_BASE = "https://baurecht.lu.ch"
LU_PAGES = [  # (category, path)
    ("Erläuterungen PBG", "/Erlaeuterungen_PBG"),
    ("Anwendungshilfen", "/Anwendungshilfen"),
    ("Einführungsverordnung", "/Einfuehrungsverordnung"),
    ("Mehrwertausgleich", "/Mehrwertausgleich"),
    ("Rückzonung", "/Rueckzonung"),
    ("Plangenehmigungsverfahren", "/Plangenehmigungsverfahren"),
    ("Abstimmung Siedlung und Verkehr", "/Abstimmung_Siedlung_Verkehr"),
]
NW_PAGE = "https://www.nw.ch/anwendungbaurecht"
_SG = "https://www.sg.ch/recht/planungs-bau-umweltrecht/Planungs_und_Baugesetz"
# Pages that list PDF commentaries: (id prefix, authority, category, page url)
BAU_PDF_PAGES = [
    ("sg", "Kanton St. Gallen", "Handbuch PBG", f"{_SG}/Handbuch_PBG_Rechtsabteilung.html"),
    ("sg", "Kanton St. Gallen", "Kreisschreiben", f"{_SG}/Kreisschreiben.html"),
    ("tg", "Kanton Thurgau", "Erläuterungen PBG",
     "https://raumentwicklung.tg.ch/publikationen-und-downloads.html/4213/dcategory/6630"),
    ("ag", "Kanton Aargau", "Erläuterungen BNR",
     "https://www.ag.ch/de/themen/planen-bauen/baurecht/erlaeuterungen-bau-und-nutzungsrecht-(bnr)"),
    ("gr", "Kanton Graubünden", "Wegleitungen Nutzungsplanung",
     "https://www.gr.ch/DE/institutionen/verwaltung/dvs/are/dienstleistungen/nutzungsplanung/Seiten/wegleitungen.aspx"),
    ("ow", "Kanton Obwalden", "Praxishandbuch Bauen ausserhalb der Bauzone",
     "https://www.ow.ch/publikationen/14995"),
]
# Single documents that are not linked from a listing page: (prefix, authority, category, title, url)
BAU_DIRECT_DOCS = [
    ("gr", "Kanton Graubünden", "Arbeitshilfe KRG", "Arbeitshilfe zum KRG und zur KRVO (Stand 2010)",
     "https://www.gr.ch/DE/institutionen/verwaltung/dvs/are/publikationen/Arbeitshilfe%20zum%20KRG.pdf"),
]
# Hosts the server may contact (explicit allowlist, also checked for redirects)
ALLOWED_FETCH_HOSTS = {
    ELCOM_HOST, "www.zg.ch", "baurecht.lu.ch", "www.nw.ch",
    "www.sg.ch", "raumentwicklung.tg.ch", "www.ag.ch", "www.gr.ch", "www.ow.ch",
    "www.esti.admin.ch", "www.bfe.admin.ch", "pubdb.bfe.admin.ch", "www.swissgrid.ch",
}
LISTING_TTL = 3600  # seconds
MAX_PDF_BYTES = 25 * 1024 * 1024
DEFAULT_MAX_CHARS = 20_000
HARD_MAX_CHARS = 50_000
HTTP_TIMEOUT = 30.0
USER_AGENT = "porygon-elcom-mcp/1.0 (+https://github.com/CodeyLawyer/Porygon)"

API_KEY = os.environ.get("MCP_API_KEY", "").strip()
# Public URL of the MCP endpoint, shown on the instruction page, e.g. https://mcp.example.org/mcp
PUBLIC_URL = os.environ.get("PUBLIC_URL", "https://YOUR-SERVER/mcp").strip()
# Rate limits (see ApiKeyMiddleware): per person after a successful check, per client for the public pages,
# and a global counter of failed attempts
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "300"))
PUBLIC_RATE_LIMIT_PER_MIN = int(os.environ.get("PUBLIC_RATE_LIMIT_PER_MIN", "60"))
FAILED_AUTH_PER_MINUTE = int(os.environ.get("FAILED_AUTH_PER_MINUTE", "60"))
KEYS_FILE = os.environ.get("KEYS_FILE", "/keys/keys.json")
MAX_BODY_BYTES = 1024 * 1024  # an MCP request is small JSON
TRUST_PROXY = os.environ.get("TRUST_PROXY", "true").lower() in {"1", "true", "yes"}
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("ALLOWED_HOSTS", "localhost:*,127.0.0.1:*").split(",")
    if h.strip()
]


# --------------------------------------------------------------------------- security


class UrlNotAllowed(ValueError):
    """The URL is outside the policy (scheme, host, port, or a host that resolves to a non-public address).
    Deliberately a different type from a resolver or network failure (OSError, httpx errors): those are transient and
    may be retried, a policy violation never."""


def _check_url(url: str) -> str:
    """Only https URLs on the allowlisted hosts are allowed (also for redirects)."""
    p = urlparse(url)
    if p.scheme != "https" or p.hostname not in ALLOWED_FETCH_HOSTS or p.port not in (None, 443):
        raise UrlNotAllowed(f"URL not allowed: {url}")
    return url


_PUBLIC_HOSTS: dict[str, float] = {}  # host -> monotonic time of the last positive check
HOST_CHECK_TTL = 300  # seconds a positive answer is reused


async def assert_public_host(host: str | None) -> None:
    """The host must resolve to public addresses only. The allowlist names hosts; this stops a name that has been
    pointed at an internal address (loopback, private ranges, link-local, the metadata address, ...).

    Limit: httpx resolves the name again when it connects, so a DNS answer that changes between the two lookups is not
    caught (no pinning). `RESOLVE_CHECK=0` switches the check off (tests, hosts without DNS)."""
    if not host or os.environ.get("RESOLVE_CHECK", "1") == "0":
        return
    now = time.monotonic()
    if now - _PUBLIC_HOSTS.get(host, -1e9) < HOST_CHECK_TTL:
        return
    # A resolver failure (socket.gaierror) is not caught here: it is transient and says nothing about policy.
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise UrlNotAllowed(f"Host {host} resolves to a non-public address")
    _PUBLIC_HOSTS[host] = now


for _page in (
    WEISUNGEN_PAGES
    + MITTEILUNGEN_PAGES
    + [u for _, u in BERICHTE_PAGES + FAQ_PAGES]
    + [u for pages in COLLECTIONS.values() for _, u in pages]
    + [ZG_BOOK, NW_PAGE, MEDIEN_PAGE, ESTI_WEISUNGEN]
    + [u for _, u in BFE_PUBDB + SWISSGRID_PAGES]
    + [u for *_, u in BAU_PDF_PAGES]
    + [u for *_, u in BAU_DIRECT_DOCS]
    + [LU_BASE + path for _, path in LU_PAGES]
):
    _check_url(_page)


_http: tuple[asyncio.AbstractEventLoop, httpx.AsyncClient] | None = None


def _client() -> httpx.AsyncClient:
    """One client (connection pool) for the live tools instead of one per request. It is created on first use and
    belongs to the running event loop. No FastMCP lifespan is used for it: in stateless mode the SDK would run a
    lifespan per request. The process ends with the pool."""
    global _http
    loop = asyncio.get_running_loop()
    if _http is None or _http[0] is not loop or _http[0].is_closed():
        client = httpx.AsyncClient(
            timeout=HTTP_TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT},
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )
        _http = (loop, client)
    return _http[1]


async def _fetch(url: str, max_bytes: int | None = None) -> bytes:
    """GET with manual redirect handling so every hop is checked."""
    client = _client()
    for _ in range(5):
        _check_url(url)
        await assert_public_host(urlparse(url).hostname)
        async with client.stream("GET", url) as resp:
            if resp.is_redirect:
                url = urljoin(url, resp.headers.get("location", ""))
                continue
            resp.raise_for_status()
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                buf += chunk
                if max_bytes and len(buf) > max_bytes:
                    raise ValueError("Document exceeds size limit")
            return bytes(buf)
    raise ValueError("Too many redirects")


# --------------------------------------------------------------------------- parsing


@dataclass(frozen=True)
class Document:
    id: str  # stable asset id from the URL, e.g. "8Lka4EnFxeem"
    number: str  # "5/2025" for Weisungen, "" otherwise
    year: int
    title: str
    date: str  # as shown on the page, e.g. "21. Mai 2025"
    url: str
    category: str = ""


# <a class="download-item" aria-label="Download [5/2025 - ]Title. PDF, 212.70 kB, 21. Mai 2025" href="...">
_ANCHOR_RE = re.compile(r"<a\b[^>]*\bdownload-item\b[^>]*>", re.I)
_ATTR_RE = re.compile(r'([\w-]+)\s*=\s*"([^"]*)"')
_LABEL_RE = re.compile(
    r"^Download\s+(?:(?P<num>\d{1,2}/\d{4})\s+-\s+)?(?P<title>.*?)\.?\s+"
    r"(?P<fmt>[A-Z]{3,4}|\d{4}),\s+[\d.,]+\s*\w+,\s+(?P<date>\d{1,2}\.\s+\S+\s+\d{4})\s*$",
    re.S,
)
_ID_RE = re.compile(r"/dam/[^/]+/[^/]+/([^/]+)/")


def parse_listing(
    html: str, base_url: str, numbered: bool = False, category: str = ""
) -> list[Document]:
    items: list[Document] = []
    seen: set[str] = set()
    for m in _ANCHOR_RE.finditer(html):
        attrs = {k.lower(): unescape(v) for k, v in _ATTR_RE.findall(m.group(0))}
        lm = _LABEL_RE.match(attrs.get("aria-label", "").strip())
        href = attrs.get("href")
        if not lm or not href or lm["fmt"] not in ("PDF",) and not lm["fmt"].isdigit():
            continue  # skip XLS/XLSX attachments and unrelated links
        if numbered != bool(lm["num"]):
            continue
        try:
            url = _check_url(urljoin(base_url, href))
        except ValueError:
            continue
        im = _ID_RE.search(urlparse(url).path)
        if url in seen or not im:
            continue
        seen.add(url)
        date = lm["date"]
        items.append(
            Document(
                id=im[1],
                number=lm["num"] or "",
                year=int(lm["num"].split("/")[1]) if lm["num"] else int(date[-4:]),
                title=re.sub(r"\s+", " ", lm["title"]).strip(),
                date=date,
                url=url,
                category=category,
            )
        )
    return items


# --------------------------------------------------------------------------- cache

_listing_cache: dict[str, tuple[float, list[Document]]] = {}
_text_cache: dict[str, str] = {}
# What a listing could not load, per kind (cleared at every rebuild). A failing sub-source still must not hide the
# others, but the caller is told that the list is incomplete, and an incomplete list is cached only briefly.
_listing_notes: dict[str, list[str]] = {}
LISTING_RETRY = 60  # seconds until an incomplete listing is built again


def _note_incomplete(kind: str, what: str) -> None:
    _listing_notes.setdefault(kind, []).append(what)


def _cache_listing(kind: str, items: list[Document]) -> None:
    age = LISTING_TTL - LISTING_RETRY if _listing_notes.get(kind) else 0  # then it expires after LISTING_RETRY seconds
    _listing_cache[kind] = (time.monotonic() - age, items)


def _incomplete_note(kind: str) -> str:
    notes = _listing_notes.get(kind)
    if not notes:
        return ""
    return ("\n\nNote: this list is INCOMPLETE, the following could not be loaded just now: "
            + "; ".join(notes) + ". Try again in a minute or open the source website.")


async def _load(kind: str, pages: list[tuple[str, str]], numbered: bool) -> list[Document]:
    now = time.monotonic()
    cached = _listing_cache.get(kind)
    if cached and now - cached[0] < LISTING_TTL:
        return cached[1]
    items: list[Document] = []
    for category, page in pages:
        html = (await _fetch(page, max_bytes=10 * 1024 * 1024)).decode("utf-8", "replace")
        items += parse_listing(html, page, numbered, category)
    if not items:
        raise RuntimeError("No documents found: ElCom page layout changed or page unreachable")
    _listing_cache[kind] = (now, items)
    log.info("Loaded %d documents (%s)", len(items), kind)
    return items


async def load_listing() -> list[Document]:
    return await _load("weisungen", [("", u) for u in WEISUNGEN_PAGES], True)


async def load_mitteilungen() -> list[Document]:
    return await _load("mitteilungen", [("Mitteilungen", u) for u in MITTEILUNGEN_PAGES], False)


async def load_berichte() -> list[Document]:
    return await _load("berichte", BERICHTE_PAGES, False)


async def _cached(kind: str, builder) -> list[Document]:
    cached = _listing_cache.get(kind)
    if cached and time.monotonic() - cached[0] < LISTING_TTL:
        return cached[1]
    seen, items = set(), []
    _listing_notes[kind] = []
    for d in await builder():
        if d.id not in seen:
            seen.add(d.id)
            items.append(d)
    if not items:
        raise RuntimeError(f"No documents found for {kind} (page layout changed or unreachable)")
    _cache_listing(kind, items)
    log.info("Loaded %d documents (%s)", len(items), kind)
    return items


async def _page(url: str) -> str:
    return (await _fetch(url, max_bytes=10 * 1024 * 1024)).decode("utf-8", "replace")


def parse_medien(html: str) -> list[Document]:
    items = []
    for block in re.findall(r"<li>(.*?)</li>", html, re.S):
        hm = re.search(r'href="(/de/newnsb/[^"]+)"', block)
        tm = re.search(r"<h3[^>]*>(.*?)</h3>", block, re.S)
        dm = re.search(r'meta-info__item">([^<]*)<', block)
        if not (hm and tm and dm):
            continue
        date = _clean(dm.group(1))
        ym = re.search(r"(\d{4})$", date)
        url = _check_url(urljoin(BASE_URL, hm.group(1)))
        items.append(Document(
            id="elcom:nsb-" + hm.group(1).rsplit("/", 1)[1], number="",
            year=int(ym.group(1)) if ym else 0, title=_clean(tm.group(1)), date=date, url=url,
            category="Medienmitteilung",
        ))
    return items


def parse_bfe_pubdb(html: str, category: str) -> list[Document]:
    items = []
    for block in re.findall(r"<li\b[^>]*>(.*?)</li>", html, re.S):
        hm = re.search(r'<a[^>]*href="(/de/publication/download/\d+)"[^>]*>(.*?)</a>', block, re.S)
        fm = re.search(r"\(\s*([A-Za-z]{3,4})\s*,", _clean(block[hm.end():])) if hm else None
        if not hm or not fm or fm.group(1).upper() != "PDF":
            continue  # xlsx and other attachments are skipped
        title = _clean(hm.group(2))
        url = _check_url("https://pubdb.bfe.admin.ch" + hm.group(1))
        if title:
            items.append(Document(id=_doc_id("bfe", url), number="", year=0, title=title,
                                  date="", url=url, category=category))
    return items


_SWG_DATE_RE = re.compile(r"^(\d{1,2}\.\s+\S+\s+(\d{4}))\s*\|?\s*")


def parse_swissgrid(html: str, page_url: str, category: str) -> list[Document]:
    items = []
    for href, label in re.findall(
        r'<a[^>]*href="([^"]*/dam/[^"]*\.pdf[^"]*)"[^>]*>(.*?)</a>', html, re.S | re.I
    ):
        try:
            url = _check_url(urljoin(page_url, unescape(href)))
        except ValueError:
            continue
        text = re.sub(r"\s+PDF$", "", _clean(label))
        dm = _SWG_DATE_RE.match(text)
        date, year = (dm.group(1), int(dm.group(2))) if dm else ("", 0)
        title = text[dm.end():] if dm else text
        if title:
            items.append(Document(id=_doc_id("swg", url), number="", year=year, title=title,
                                  date=date, url=url, category=f"Swissgrid · {category}"))
    return items


async def _medien() -> list[Document]:
    return parse_medien(await _page(MEDIEN_PAGE))


async def _esti_weisungen() -> list[Document]:
    return parse_pdf_links(await _page(ESTI_WEISUNGEN), ESTI_WEISUNGEN, "esti", "ESTI", "Weisung")


async def _esti_mitteilungen() -> list[Document]:
    import dataclasses

    first = ESTI_MITT_YEAR.format(year=time.localtime().tm_year)
    years = sorted(
        {int(y) for y in re.findall(r"/esti-mitteilungen/(\d{4})\b", await _page(first))},
        reverse=True,
    )
    out: list[Document] = []
    for y in years:
        url = ESTI_MITT_YEAR.format(year=y)
        try:
            docs = parse_pdf_links(await _page(url), url, "esti", "ESTI", "Mitteilung")
        except Exception as exc:  # noqa: BLE001
            log.warning("ESTI Mitteilungen %s failed: %s: %s", y, type(exc).__name__, exc)
            _note_incomplete("esti-mitteilungen", f"ESTI notices of {y}")
            continue
        out += [dataclasses.replace(d, year=y) for d in docs]
        await asyncio.sleep(0.5)
    return out


async def _bfe() -> list[Document]:
    out: list[Document] = []
    for category, url in BFE_PUBDB:
        out += parse_bfe_pubdb(await _page(url), category)
    return out


async def _swissgrid() -> list[Document]:
    out: list[Document] = []
    for category, url in SWISSGRID_PAGES:
        out += parse_swissgrid(await _page(url), url, category)
    return out


# kinds served by list_dokumente(kind) / get_dokument besides the plain ElCom page collections
CUSTOM_KINDS = {
    "medienmitteilungen": _medien,
    "esti-weisungen": _esti_weisungen,
    "esti-mitteilungen": _esti_mitteilungen,
    "bfe": _bfe,
    "swissgrid": _swissgrid,
}
ALL_KINDS = list(COLLECTIONS) + list(CUSTOM_KINDS)


async def load_collection(kind: str) -> list[Document]:
    if kind in CUSTOM_KINDS:
        return await _cached(kind, CUSTOM_KINDS[kind])
    return await _load(kind, COLLECTIONS[kind], False)


async def find_document(key: str) -> Document | None:
    """Look up a document id across all non-numbered collections."""
    loaders = [load_mitteilungen, load_berichte] + [
        (lambda k=k: load_collection(k)) for k in ALL_KINDS
    ]
    for loader in loaders:
        for d in await loader():
            if d.id == key:
                return d
    return None


@dataclass(frozen=True)
class FaqItem:
    category: str
    question: str
    answer: str
    url: str


_ACC_ITEM_RE = re.compile(r'<li class="accordion__item">(.*?)</div></div></li>', re.S)
_ACC_TITLE_RE = re.compile(r'<h3 class="accordion__title">(.*?)</h3>', re.S)


def _html_to_text(fragment: str) -> str:
    t = re.sub(r"(?is)<(script|style|svg)\b.*?</\1>", "", fragment)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</tr>", "\n", t)
    t = re.sub(r"(?i)<li\b[^>]*>", "- ", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = unescape(t)
    t = re.sub(r"[ \t\xa0]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()


def parse_faq(html: str, category: str, url: str) -> list[FaqItem]:
    items = []
    for m in _ACC_ITEM_RE.finditer(html):
        body = m.group(1)
        tm = _ACC_TITLE_RE.search(body)
        cm = body.find('class="accordion__content"')
        cm = body.find(">", cm) + 1 if cm >= 0 else -1  # skip the opening tag itself
        if not tm or cm <= 0:
            continue
        items.append(
            FaqItem(category, _html_to_text(tm.group(1)), _html_to_text(body[cm:]), url)
        )
    return items


_faq_cache: tuple[float, list[FaqItem]] | None = None


async def load_faq() -> list[FaqItem]:
    global _faq_cache
    now = time.monotonic()
    if _faq_cache and now - _faq_cache[0] < LISTING_TTL:
        return _faq_cache[1]
    items: list[FaqItem] = []
    for category, page in FAQ_PAGES:
        html = (await _fetch(page, max_bytes=10 * 1024 * 1024)).decode("utf-8", "replace")
        items += parse_faq(html, category, page)
    if not items:
        raise RuntimeError("No FAQ entries found: ElCom page layout changed or page unreachable")
    _faq_cache = (now, items)
    log.info("Loaded %d FAQ entries", len(items))
    return items


# ----- building-law commentaries (Zug, Luzern, Nidwalden) -----


def _is_pdf_url(url: str) -> bool:
    return urlparse(url).path.lower().endswith(".pdf")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _html_main_text(html: str) -> str:
    """Text of the main content of a zg.ch commentary page."""
    m = re.search(r'<article\b[^>]*\bid="content"[^>]*>(.*?)</article>', html, re.S)
    body = m.group(1) if m else ""
    if not body:  # admin.ch pages (e.g. ElCom press releases): main content area
        m = (re.search(r"<main\b[^>]*>(.*?)</main>", html, re.S)
             or re.search(r"<article\b[^>]*>(.*?)</article>", html, re.S)
             or re.search(r"<body\b[^>]*>(.*?)</body>", html, re.S))
        body = re.sub(r"(?s)<(nav|header|footer|aside|form)\b.*?</\1>", "", m.group(1)) if m else ""
    body = re.sub(r'(?s)<h\d class="hiddenStructure[^"]*">.*?</h\d>', "", body)
    body = re.sub(r'(?s)<span id="social-tags-body".*?</span>\s*</span>', "", body)
    return _html_to_text(body)


def parse_zug_index(html: str) -> list[Document]:
    items, seen = [], set()
    for u, label in re.findall(
        r'<a [^>]*href="(https://www\.zg\.ch/[^"#?]+)"[^>]*>(.*?)</a>', html, re.S
    ):
        if not u.startswith(ZG_BOOK + "/"):
            continue
        slug = u[len(ZG_BOOK) + 1 :]
        title = _clean(label)
        if slug in seen or not title or slug.split("/")[0] in {
            "index-tab", "bookdocuments-tab", "keywords-tab", "feedback_view",
            "export_pdf", "@@book_reader_view", "@@megaphone_news",
        }:
            continue
        seen.add(slug)
        part = "V PBG" if slug.startswith("kommentar-v-pbg") else "PBG"
        items.append(
            Document(
                id=f"zg:{slug}", number="", year=0, title=title, date="",
                url=u, category=f"Kanton Zug · Kommentar {part}",
            )
        )
    return items


def parse_luzern(html: str, page_url: str, category: str) -> list[Document]:
    items = []
    m = re.search(r"(?s)<main.*?</main>", html)
    for href, attrs, label in re.findall(
        r'<a [^>]*?href="([^"]+\.pdf[^"]*)"([^>]*)>(.*?)</a>', m.group(0) if m else "", re.S | re.I
    ):
        try:
            url = _check_url(urljoin(page_url, unescape(href)))
        except ValueError:
            continue
        tm = re.search(r'title="([^"]*)"', attrs)
        title = _clean(tm.group(1)) if tm and tm.group(1) else _clean(label)
        if not title:
            continue
        path = urlparse(url).path
        items.append(
            Document(
                id="lu:" + re.sub(r"^/-/media/Baurecht/Dokumente/|\.pdf$", "", path, flags=re.I),
                number="", year=0, title=title, date="", url=url,
                category=f"Kanton Luzern · {category}",
            )
        )
    return items


def parse_nidwalden(html: str) -> list[Document]:
    items = []
    for href, label in re.findall(r'<a [^>]*href="([^"]+\.pdf[^"]*)"[^>]*>(.*?)</a>', html, re.S):
        try:
            url = _check_url(urljoin(NW_PAGE, unescape(href)))
        except ValueError:
            continue
        m = re.search(r"/_docn/(\d+)/", url)
        if m:
            items.append(
                Document(
                    id=f"nw:{m.group(1)}", number="", year=0,
                    title=_clean(label) or "Praxishilfe PBG", date="", url=url,
                    category="Kanton Nidwalden · Praxishilfe PBG",
                )
            )
    return items


_LINK_RE = re.compile(r'<a\b[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_DOC_HREF_RE = re.compile(r"\.pdf(?:$|[?#])|/_docn?/\d+", re.I)
_SIZE_SUFFIX_RE = re.compile(r"\s*\((?:[^()]*(?:PDF|kB|KB|MB)[^()]*)\)\s*$")


def _doc_id(prefix: str, url: str) -> str:
    """Stable id from host and path (ignores query strings such as revision counters)."""
    p = urlparse(url)
    return f"{prefix}:" + hashlib.sha1((p.hostname + p.path).encode()).hexdigest()[:10]


def parse_pdf_links(
    html: str, page_url: str, prefix: str, authority: str, category: str
) -> list[Document]:
    items = []
    for href, label in _LINK_RE.findall(html):
        href = unescape(href)
        if not _DOC_HREF_RE.search(href):
            continue
        try:
            url = _check_url(urljoin(page_url, href))
        except ValueError:
            continue
        title = _SIZE_SUFFIX_RE.sub("", _clean(label))
        if not title:
            continue
        items.append(
            Document(
                id=_doc_id(prefix, url), number="", year=0, title=title, date="",
                url=url, category=f"{authority} · {category}",
            )
        )
    return items


async def _bau_pdf_pages() -> list[Document]:
    out: list[Document] = []
    for prefix, authority, category, page in BAU_PDF_PAGES:
        try:
            html = (await _fetch(page, max_bytes=5_000_000)).decode("utf-8", "replace")
            out += parse_pdf_links(html, page, prefix, authority, category)
        except Exception as exc:  # noqa: BLE001  one failing page must not hide the rest
            log.warning("Building-law page %s failed: %s: %s", page, type(exc).__name__, exc)
            _note_incomplete("baukommentare", f"{authority} ({category})")
    for prefix, authority, category, title, url in BAU_DIRECT_DOCS:
        out.append(
            Document(
                id=_doc_id(prefix, url), number="", year=0, title=title, date="",
                url=url, category=f"{authority} · {category}",
            )
        )
    return out


async def load_baukommentare() -> list[Document]:
    cached = _listing_cache.get("baukommentare")
    if cached and time.monotonic() - cached[0] < LISTING_TTL:
        return cached[1]
    items: list[Document] = []
    _listing_notes["baukommentare"] = []
    sources = [  # a failing source must not hide the others
        ("Zug", lambda: _zug()), ("Luzern", lambda: _luzern()), ("Nidwalden", lambda: _nw()),
        ("SG/TG/AG/GR/OW", lambda: _bau_pdf_pages()),
    ]
    for name, fn in sources:
        try:
            items += await fn()
        except Exception as exc:  # noqa: BLE001
            log.warning("Building-law source %s failed: %s: %s", name, type(exc).__name__, exc)
            _note_incomplete("baukommentare", name)
    if not items:
        raise RuntimeError("No building-law commentaries found (pages changed or unreachable)")
    seen, unique = set(), []
    for d in items:
        if d.id not in seen:  # same document listed on several pages
            seen.add(d.id)
            unique.append(d)
    _cache_listing("baukommentare", unique)
    log.info("Loaded %d building-law commentaries", len(unique))
    return unique


async def _zug() -> list[Document]:
    html = (await _fetch(ZG_BOOK + "/index-tab", max_bytes=5_000_000)).decode("utf-8", "replace")
    return parse_zug_index(html)


async def _luzern() -> list[Document]:
    out: list[Document] = []
    for category, path in LU_PAGES:
        page = LU_BASE + path
        html = (await _fetch(page, max_bytes=5_000_000)).decode("utf-8", "replace")
        out += parse_luzern(html, page, category)
    return out


async def _nw() -> list[Document]:
    html = (await _fetch(NW_PAGE, max_bytes=5_000_000)).decode("utf-8", "replace")
    return parse_nidwalden(html)


async def load_text(w: Document) -> str:
    if w.url in _text_cache:
        return _text_cache[w.url]
    data = await _fetch(w.url, max_bytes=MAX_PDF_BYTES)
    text = extract_text(data, w.url)
    if len(_text_cache) >= 50:  # bound memory: drop oldest entry
        _text_cache.pop(next(iter(_text_cache)))
    _text_cache[w.url] = text
    return text


def _pdfium_pages(data: bytes) -> list[str]:
    """Whole document through pdfium, for a file pypdf cannot open. Without pdfium (the server image) the error stays."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise RuntimeError("This PDF cannot be read (pypdf refused it and pdfium is not installed)") from None
    pdf = pdfium.PdfDocument(data)
    try:
        return [f"--- Seite {i + 1} ---\n{pdf[i].get_textpage().get_text_range().strip()}" for i in range(len(pdf))]
    finally:
        pdf.close()


def _pdf_page_text(page, data: bytes, index: int) -> str:
    """Text of one PDF page. A page pypdf refuses (e.g. LimitReachedError "maximum number of tokens per stream")
    must not make the whole document unreadable: try pdfium (installed with OCR), else leave the page empty. A
    document in which no page yields text still ends in the "no extractable text" path (and so in OCR)."""
    try:
        return (page.extract_text() or "").strip()
    except Exception:  # noqa: BLE001  pypdf raises many types on damaged or very complex pages
        try:
            import pypdfium2 as pdfium

            pdf = pdfium.PdfDocument(data)
            try:
                return pdf[index].get_textpage().get_text_range().strip()
            finally:
                pdf.close()
        except Exception:  # noqa: BLE001
            return ""


def extract_text(data: bytes, url: str) -> str:
    """Text of a fetched PDF or zg.ch commentary page (also used by the weekly crawler)."""
    if data[:5] == b"%PDF-" or _is_pdf_url(url):
        try:
            reader = PdfReader(io.BytesIO(data))
            pages = []
            for i, page in enumerate(reader.pages, 1):
                pages.append(f"--- Seite {i} ---\n{_pdf_page_text(page, data, i - 1)}")
        except Exception:  # noqa: BLE001  pypdf refuses the file itself (e.g. LimitReachedError on the page tree)
            pages = _pdfium_pages(data)
        text = "\n\n".join(pages)
        if not re.search(r"\w", re.sub(r"--- Seite \d+ ---", "", text)):
            raise RuntimeError(
                "This PDF has no extractable text (probably a scan; the live tools do not run OCR, the weekly crawler does)"
            )
        return text
    text = _html_main_text(data.decode("utf-8", "replace"))
    if not text:
        raise RuntimeError("No text found on this page (layout changed?)")
    return text


def _page_text(text: str, offset: int, max_chars: int) -> tuple[str, str]:
    offset = max(0, offset)
    max_chars = max(1, min(max_chars, HARD_MAX_CHARS))
    chunk = text[offset : offset + max_chars]
    end = offset + len(chunk)
    if end < len(text):
        foot = f"[chars {offset}-{end} of {len(text)}; continue with offset={end}]"
    else:
        foot = f"[chars {offset}-{end} of {len(text)}; end of document]"
    return chunk, foot


def _filter(items: list[Document], year: Optional[int], query: Optional[str]) -> list[Document]:
    if year is not None:
        items = [w for w in items if w.year == year]
    if query:
        words = query.lower().split()
        items = [w for w in items if all(x in f"{w.number} {w.title}".lower() for x in words)]
    return items


# --------------------------------------------------------------------------- MCP

# Every tool only reads. The live tools fetch from the source websites (open world); the index tools read the local
# SQLite index only.
LIVE_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)
INDEX_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

mcp = FastMCP(
    "porygon",
    instructions=(
        "Porygon gives access to public documents of Swiss energy and telecom regulation: ElCom "
        "(Weisungen, Mitteilungen, Verfuegungen, Berichte, Stellungnahmen, FAQ, Medienmitteilungen), "
        "ESTI, BFE, Swissgrid, Pronovo, EDOEB, BACS, BAKOM, EnDK, EnergieSchweiz, Preisueberwacher, "
        "METAS, BKB and KBOB (public procurement), BAFU, ComCom, WEKO, commentaries on "
        "cantonal building law (ZG, LU, NW, SG, TG, AG, GR, OW) and, if enabled, VSE association "
        "documents. No law texts and no court decisions.\n"
        "How to use it:\n"
        "1. Question about content: search_documents first (optionally with source), then read the "
        "best hits with get_indexed_document. Use short queries; all words must appear.\n"
        "2. What is new: list_neuigkeiten (state of the weekly crawl).\n"
        "3. Latest ElCom items or browsing a collection: list_weisungen, list_mitteilungen, "
        "list_berichte, list_dokumente (kind=...) and the matching get_* tool. These read the "
        "websites live.\n"
        "4. Building law: list_baukommentare / get_baukommentar; always name the canton.\n"
        "5. Common questions: search_faq. Overview of sources and index state: quellen_uebersicht.\n"
        "Rules: the results are extracts of documents, not legal advice and not legally binding "
        "(building-law commentaries in particular). Always cite the title and the source URL, "
        "state the document date and mention if the text comes from OCR (may contain errors). "
        "If nothing is found, say so; do not invent content. Do not pass personal or customer data."
    ),
    host=HOST,
    port=PORT,
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=ALLOWED_HOSTS,
        allowed_origins=[f"https://{h}" for h in ALLOWED_HOSTS if "*" not in h]
        + ["http://localhost:*", "http://127.0.0.1:*"],
    ),
)


_LANDING = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "index.html")


@mcp.custom_route("/", methods=["GET"])
async def landing(_: Request) -> HTMLResponse:
    """Instruction page for users (no secrets; the MCP endpoint itself needs the API key)."""
    try:
        with open(_LANDING, encoding="utf-8") as f:
            html = f.read()
    except OSError:
        return HTMLResponse("Porygon MCP server. Endpoint: /mcp", status_code=200)
    html = html.replace("__MCP_URL__", escape(PUBLIC_URL))
    return HTMLResponse(
        html,
        headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                                       "form-action 'none'; frame-ancestors 'none'",
            "Cache-Control": "no-cache",
        },
    )


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


STATUS_STALE_DAYS = float(os.environ.get("STATUS_STALE_DAYS", "9"))


@mcp.custom_route("/status", methods=["GET"])
async def status(_: Request) -> PlainTextResponse:
    """Data status for an external monitor, without details: 200 ok / degraded, 503 stale / failed / nodata.

    stale = no successful crawl for STATUS_STALE_DAYS days, failed = a source has an open alert (nothing listed,
    blocked, layout changed), degraded = only single documents are defective."""
    con = store.connect_ro()
    try:
        state = store.data_status(con, STATUS_STALE_DAYS)
    finally:
        if con is not None:
            con.close()
    return PlainTextResponse(state, status_code=200 if state in ("ok", "degraded") else 503,
                             headers={"Cache-Control": "no-store"})


@mcp.tool(annotations=LIVE_READ_ONLY)
async def list_weisungen(year: Optional[int] = None, query: Optional[str] = None) -> str:
    """List ElCom directives (Weisungen) published on elcom.admin.ch.

    Use when: you want the current list of directives (always live). For questions about the
    content of directives use search_documents (source "elcom") first.

    Args:
        year: Only directives of this year (e.g. 2025).
        query: Case-insensitive words that must all appear in number or title
            (e.g. "Grundversorgung").
    Returns one line per directive: number | date | title.
    Documents may be in German or French; XLS forms are not listed.
    """
    items = _filter(await load_listing(), year, query)
    if not items:
        return "No directives found for these filters."
    lines = [f"{w.number} | {w.date} | {w.title}" for w in items]
    return f"{len(items)} directive(s):\n" + "\n".join(lines)


@mcp.tool(annotations=LIVE_READ_ONLY)
async def get_weisung(
    number: str, offset: int = 0, max_chars: int = DEFAULT_MAX_CHARS
) -> str:
    """Return the extracted text of one ElCom directive PDF.

    Args:
        number: Directive number as "N/YYYY", e.g. "5/2025" (see list_weisungen).
        offset: Character offset to start from (for paging long documents).
        max_chars: Maximum characters to return (default 20000, max 50000).
    The result states the total length and the next offset if more text is available.
    """
    num = number.strip().replace("-", "/")
    if not re.fullmatch(r"\d{1,2}/\d{4}", num):
        return 'Invalid number. Use the format "5/2025".'
    matches = [w for w in await load_listing() if w.number == num]
    if not matches:
        return f"Directive {num} not found. Use list_weisungen to see available numbers."
    w = matches[0]
    chunk, foot = _page_text(await load_text(w), offset, max_chars)
    head = f"Weisung {w.number} ({w.date}): {w.title}\nSource: {w.url}\n"
    if matches[1:]:
        head += f"Note: {len(matches)} documents share this number; showing the first.\n"
    return f"{head}\n{chunk}\n\n{foot}"


@mcp.tool(annotations=LIVE_READ_ONLY)
async def list_mitteilungen(year: Optional[int] = None, query: Optional[str] = None) -> str:
    """List ElCom communications (Mitteilungen) published on elcom.admin.ch.

    Use when: you want the current list of communications (always live). For questions about
    the content use search_documents (source "elcom") first.

    Mitteilungen are guidance papers, FAQs, fact sheets and position papers.
    They have no number; each has an id used by get_mitteilung.

    Args:
        year: Only communications of this year (publication date on the page).
        query: Case-insensitive words that must all appear in the title.
    Returns one line per document: id | date | title. XLSX attachments are not listed.
    """
    items = _filter(await load_mitteilungen(), year, query)
    if not items:
        return "No communications found for these filters."
    lines = [f"{w.id} | {w.date} | {w.title}" for w in items]
    return f"{len(items)} communication(s):\n" + "\n".join(lines)


@mcp.tool(annotations=LIVE_READ_ONLY)
async def get_mitteilung(
    id: str, offset: int = 0, max_chars: int = DEFAULT_MAX_CHARS
) -> str:
    """Return the extracted text of one ElCom communication (Mitteilung) PDF.

    Args:
        id: Document id from list_mitteilungen (e.g. "W4upyVaaTsmm").
        offset: Character offset to start from (for paging long documents).
        max_chars: Maximum characters to return (default 20000, max 50000).
    The result states the total length and the next offset if more text is available.
    """
    key = id.strip()
    w = next((x for x in await load_mitteilungen() if x.id == key), None)
    if not w:
        return f"Communication {key!r} not found. Use list_mitteilungen to see available ids."
    chunk, foot = _page_text(await load_text(w), offset, max_chars)
    head = f"Mitteilung ({w.date}): {w.title}\nSource: {w.url}\n"
    return f"{head}\n{chunk}\n\n{foot}"


@mcp.tool(annotations=LIVE_READ_ONLY)
async def list_berichte(
    year: Optional[int] = None, query: Optional[str] = None, category: Optional[str] = None
) -> str:
    """List ElCom reports and studies (Berichte und Studien) on elcom.admin.ch.

    Categories: "Tätigkeitsberichte" (annual reports), "Versorgungssicherheit"
    (security of supply), "Marktüberwachung" (market monitoring), "Weitere Fachberichte",
    and "Marktberichte" (weekly market reports, 300+ entries). Marktberichte are only
    listed when category="Marktberichte" is given, so they do not flood other searches.

    Args:
        year: Only documents of this year (publication date on the page).
        query: Case-insensitive words that must all appear in the title.
        category: Restrict to one category (case-insensitive, partial match allowed).
    Returns one line per document: id | date | category | title.
    """
    items = await load_berichte()
    if category:
        c = category.lower()
        items = [w for w in items if c in w.category.lower()]
    else:
        items = [w for w in items if w.category != "Marktberichte"]
    items = _filter(items, year, query)
    if not items:
        return "No reports found for these filters."
    lines = [f"{w.id} | {w.date} | {w.category} | {w.title}" for w in items]
    return f"{len(items)} report(s):\n" + "\n".join(lines)


@mcp.tool(annotations=LIVE_READ_ONLY)
async def get_bericht(
    id: str, offset: int = 0, max_chars: int = DEFAULT_MAX_CHARS
) -> str:
    """Return the extracted text of one ElCom report or study PDF.

    Reports can be long (hundreds of pages); page through them with offset.

    Args:
        id: Document id from list_berichte (e.g. "W4upyVaaTsmm").
        offset: Character offset to start from (for paging long documents).
        max_chars: Maximum characters to return (default 20000, max 50000).
    The result states the total length and the next offset if more text is available.
    """
    key = id.strip()
    w = next((x for x in await load_berichte() if x.id == key), None)
    if not w:
        return f"Report {key!r} not found. Use list_berichte to see available ids."
    chunk, foot = _page_text(await load_text(w), offset, max_chars)
    head = f"Bericht [{w.category}] ({w.date}): {w.title}\nSource: {w.url}\n"
    return f"{head}\n{chunk}\n\n{foot}"


@mcp.tool(annotations=LIVE_READ_ONLY)
async def list_dokumente(
    kind: str, year: Optional[int] = None, query: Optional[str] = None
) -> str:
    """List further document collections (ElCom decisions, opinions, newsletters, press releases; ESTI, BFE, Swissgrid).

    Use when: you want to browse a whole collection by kind. For a topic or keyword use
    search_documents instead; for "what is new" use list_neuigkeiten.

    Args:
        kind: ElCom: "stellungnahmen" (consultation responses), "newsletter" (monthly
            archive), "veranstaltungen" (Informationsveranstaltungen for network operators),
            "verfuegungen" (ElCom decisions, 1000+), "medienmitteilungen" (press releases,
            only the newest are listed on the site). ESTI (Eidg. Starkstrominspektorat):
            "esti-weisungen" (technical directives), "esti-mitteilungen" (notices 2004-today).
            BFE: "bfe" (selected publications on smart grids and connection conditions).
            Swissgrid: "swissgrid" (ancillary services, tariffs, grid connection documents).
        year: Only documents of this year (publication date on the page).
        query: Case-insensitive words that must all appear in the title.
    Returns one line per document: id | date | title. Read one with get_dokument.
    Documents may be in German or French.
    """
    k = kind.strip().lower()
    if k not in ALL_KINDS:
        return f"Unknown kind {kind!r}. Use one of: {', '.join(ALL_KINDS)}."
    items = _filter(await load_collection(k), year, query)
    if not items:
        return "No documents found for these filters." + _incomplete_note(k)
    lines = [f"{w.id} | {w.date} | {w.title}" for w in items]
    return f"{len(items)} document(s):\n" + "\n".join(lines) + _incomplete_note(k)


@mcp.tool(annotations=LIVE_READ_ONLY)
async def get_dokument(id: str, offset: int = 0, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Return the extracted text of a document PDF by id.

    Works for ids from list_dokumente, list_mitteilungen and list_berichte
    (Stellungnahmen, Newsletter, Veranstaltungen, Mitteilungen, Berichte).

    Args:
        id: Document id, e.g. "W4upyVaaTsmm".
        offset: Character offset to start from (for paging long documents).
        max_chars: Maximum characters to return (default 20000, max 50000).
    The result states the total length and the next offset if more text is available.
    """
    key = id.strip()
    w = await find_document(key)
    if not w:
        return f"Document {key!r} not found. Use one of the list_* tools to see available ids."
    chunk, foot = _page_text(await load_text(w), offset, max_chars)
    head = f"[{w.category or 'Dokument'}] ({w.date}): {w.title}\nSource: {w.url}\n"
    return f"{head}\n{chunk}\n\n{foot}"


@mcp.tool(annotations=LIVE_READ_ONLY)
async def search_faq(
    query: Optional[str] = None, category: Optional[str] = None, max_chars: int = 15_000
) -> str:
    """Search the ElCom FAQ pages (Haeufige Fragen) and return matching Q&A with answers.

    Categories: "Grundversorgung", "Smart Meter", "Stromtarife", "Sunshine-Regulierung" (ElCom),
    "BFE Herkunftsnachweis" (Federal Office of Energy, guarantees of origin).
    (PDF FAQs such as "Fragen und Antworten zur Energiestrategie 2050" are under
    list_berichte category "Weitere FAQ".)

    Args:
        query: Case-insensitive words that must all appear in question or answer.
            If omitted, only the list of questions is returned (no answers).
        category: Restrict to one category (case-insensitive, partial match allowed).
        max_chars: Maximum characters of answers to return (default 15000).
    """
    items = await load_faq()
    if category:
        c = category.lower()
        items = [i for i in items if c in i.category.lower()]
    if not query:
        if not items:
            return "No FAQ entries found for this category."
        return f"{len(items)} question(s):\n" + "\n".join(
            f"[{i.category}] {i.question}" for i in items
        )
    words = query.lower().split()
    hits = [i for i in items if all(w in f"{i.question} {i.answer}".lower() for w in words)]
    if not hits:
        return "No FAQ entries found for this query."
    out, used = [], 0
    max_chars = max(1, min(max_chars, HARD_MAX_CHARS))
    for n, i in enumerate(hits):
        block = f"[{i.category}] {i.question}\n{i.answer}\nSource: {i.url}"
        if used + len(block) > max_chars and out:
            out.append(f"[{len(hits) - n} more match(es) omitted; narrow the query or category]")
            break
        out.append(block)
        used += len(block)
    return f"{len(hits)} match(es):\n\n" + "\n\n".join(out)


@mcp.tool(annotations=LIVE_READ_ONLY)
async def list_baukommentare(
    authority: Optional[str] = None, query: Optional[str] = None
) -> str:
    """List commentaries on local planning and building law (Baurecht) of public authorities.

    Use when: a question concerns cantonal building law. Always name the canton (authority);
    the commentaries differ per canton and are not legally binding. Content search across all
    cantons: search_documents with source "baurecht".

    Included authorities (cantons): Zug (Kommentar zum PBG und zur V PBG, one entry per
    paragraph), Luzern (Erläuterungen zum PBG and further aids), Nidwalden (Praxishilfe
    PBG), St. Gallen (Handbuch PBG, Kreisschreiben), Thurgau (Erläuterungen PBG),
    Aargau (Erläuterungen zum Bau- und Nutzungsrecht), Graubünden (Arbeitshilfe KRG,
    Wegleitungen Nutzungsplanung, Musterbaugesetz), Obwalden (Praxishandbuch Bauen
    ausserhalb der Bauzone). Each canton has its own planning law, so name the
    canton when asking. These are explanatory aids, not legally binding, and some are
    outdated (e.g. Graubünden Arbeitshilfe KRG from 2010); the original (Source link) and
    the responsible authority are authoritative.

    Args:
        authority: Restrict to an authority, e.g. "Zug", "Luzern", "St. Gallen", "Thurgau".
        query: Case-insensitive words that must all appear in category or title
            (e.g. "Abstand", "§ 7", "Gewässer"). Matches titles only, not full text.
    Returns one line per entry: id | category | title | url.
    """
    items = await load_baukommentare()
    if authority:
        a = authority.lower()
        items = [d for d in items if a in d.category.lower()]
    if query:
        words = query.lower().split()
        items = [d for d in items if all(x in f"{d.category} {d.title}".lower() for x in words)]
    if not items:
        return "No commentaries found for these filters." + _incomplete_note("baukommentare")
    lines = [f"{d.id} | {d.category} | {d.title} | {d.url}" for d in items]
    return f"{len(items)} entr(y/ies):\n" + "\n".join(lines) + _incomplete_note("baukommentare")


@mcp.tool(annotations=LIVE_READ_ONLY)
async def get_baukommentar(id: str, offset: int = 0, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Return the text of one building-law commentary entry (PDF or web page) by id.

    Args:
        id: Entry id from list_baukommentare (e.g. "zg:kommentar-pbg/..." or "lu:...").
        offset: Character offset to start from (for paging).
        max_chars: Maximum characters to return (default 20000, max 50000).
    The result names the authority and the source URL. Explanatory aids are not legally
    binding; check the original source and the responsible authority.
    """
    key = id.strip()
    w = next((d for d in await load_baukommentare() if d.id == key), None)
    if not w:
        return f"Entry {key!r} not found. Use list_baukommentare to see available ids."
    chunk, foot = _page_text(await load_text(w), offset, max_chars)
    head = f"[{w.category}] {w.title}\nSource: {w.url}\n"
    return f"{head}\n{chunk}\n\n{foot}"


EXPOSE_VSE = os.environ.get("EXPOSE_VSE", "").lower() in {"1", "true", "yes"}
SOURCE_LABEL = {
    "elcom": "ElCom", "baurecht": "Baurecht", "esti": "ESTI", "bfe": "BFE",
    "swissgrid": "Swissgrid", "pronovo": "Pronovo", "edoeb": "EDÖB", "bacs": "BACS",
    "bakom": "BAKOM", "endk": "EnDK", "energieschweiz": "EnergieSchweiz",
    "preisueberwacher": "Preisüberwacher", "metas": "METAS", "bkb": "BKB", "kbob": "KBOB", "bafu": "BAFU",
    "comcom": "ComCom", "weko": "WEKO", "vse": "VSE (Mitgliederinhalt)",
}


def _search_sources(source: Optional[str]) -> list[str]:
    allowed = ["elcom", "baurecht", "esti", "bfe", "swissgrid", "pronovo", "edoeb", "bacs", "bakom",
               "endk", "energieschweiz", "preisueberwacher", "metas", "bkb", "kbob", "bafu", "comcom",
               "weko"] + (["vse"] if EXPOSE_VSE else [])
    if not source:
        return allowed
    s = source.strip().lower()
    return [s] if s in allowed else []


@mcp.tool(annotations=INDEX_READ_ONLY)
async def search_documents(
    query: str, source: Optional[str] = None, category: Optional[str] = None, limit: int = 8
) -> str:
    """Full-text search over the weekly index of documents (PDF text, not only titles).

    Use when: this is the default starting point for any question about content. Then read
    the best hits with get_indexed_document. Narrow with source/category if the topic is clear;
    use several short queries rather than one long one (all words must appear).

    Sources: "elcom" (Weisungen, Mitteilungen, Verfügungen, Medienmitteilungen, Berichte,
    Stellungnahmen, Informationsveranstaltungen; not the weekly Marktberichte), "baurecht"
    (cantonal building-law commentaries, see list_baukommentare), "esti" (Weisungen and
    Mitteilungen of the Starkstrominspektorat), "bfe" (selected Federal Office of Energy
    publications), "swissgrid" (ancillary services, tariffs, grid connection), "pronovo"
    (guarantees of origin, feed-in support, FAQ), "edoeb" (data protection guidance of the
    Federal Data Protection Commissioner), "bacs" (cyber security, reporting duty for critical
    infrastructure), "bakom" (telecom regulation, broadband, prices), "endk" (energy directors
    of the cantons: positions, MuKEn model provisions), "energieschweiz" (EV charging
    infrastructure, municipalities, companies, renewables; practice pages), "preisueberwacher"
    (price supervisor: gas, district heating, water and electricity tariffs, recommendations),
    "metas" (metering of electricity and heat, EV charging stations, verification), "bkb" and
    "kbob" (public procurement: guides, model contracts, price adjustment), "bafu" (enforcement
    aids: NISV for power lines and mobile antennas, noise, soil, EIA, refrigerants), "comcom"
    (telecom network access, interconnection, decisions), "weko" (competition law notices and
    leaflets), "vse" (VSE association documents, member content; only if enabled). Omit source to search all. The index is rebuilt
    weekly, so very recent documents may be missing; list_* tools are always current.

    Args:
        query: Words that must all appear (prefix match, e.g. "Grundversorgung Eigenproduktion").
        source: Optional "elcom", "baurecht", "esti", "bfe", "swissgrid", "pronovo", "edoeb",
            "bacs", "bakom", "endk", "energieschweiz", "preisueberwacher", "metas", "bkb", "kbob",
            "bafu", "comcom" or "weko".
        category: Optional category filter (partial match, e.g. "Thurgau", "Weisung").
        limit: Maximum hits (default 8, max 30).
    Returns hits with id, source, category, title, URL and a text snippet ([word] marks
    matches). Read a hit in full with get_indexed_document. Results are extracts of the
    original documents; check the source, they are not legal advice.
    """
    con = store.connect_ro()
    if con is None:
        return "The full-text index does not exist yet (weekly crawler has not run)."
    try:
        srcs = _search_sources(source)
        if not srcs:
            return f"Unknown or unavailable source. Use one of: {', '.join(_search_sources(None))}, or omit it."
        hits = store.search(con, query, srcs, category, limit)
        stand = []
        for s in srcs:
            lr = store.last_run(con, s)
            if lr:
                stand.append(f"{SOURCE_LABEL[s]}: {store.fmt_time(lr['finished'])}")
    finally:
        con.close()
    if not hits:
        return "No hits. (Index state: " + (", ".join(stand) or "empty") + ")"
    out = [f"{len(hits)} hit(s); index state: {', '.join(stand)}\n"]
    for h in hits:
        out.append(
            f"[{SOURCE_LABEL.get(h.source, h.source)} · {h.category}] {h.title}"
            + (f" ({h.date})" if h.date else "")
            + f"\nid: {h.id}\nSource: {h.url}\n...{h.snippet}...\n"
        )
    return "\n".join(out)


def _parse_since(since: Optional[str], days: int) -> float:
    if since and since.strip():
        s = since.strip()
        for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
            try:
                return time.mktime(time.strptime(s, fmt))
            except ValueError:
                pass
        raise ValueError("Date must be DD.MM.YYYY or YYYY-MM-DD.")
    return time.time() - max(1, min(days, 365)) * 86400


@mcp.tool(annotations=INDEX_READ_ONLY)
async def list_neuigkeiten(
    since: Optional[str] = None, days: int = 14, source: Optional[str] = None,
    category: Optional[str] = None, limit: int = 40,
) -> str:
    """List documents that are new or changed in the weekly index (what is new?).

    Newest first. Based on the weekly crawl, so the state is at most about a week old; for the
    very latest ElCom items use list_weisungen / list_mitteilungen. Sources as in
    search_documents. Documents of a source's very first crawl count as baseline, not news.

    Args:
        since: Optional start date, DD.MM.YYYY or YYYY-MM-DD. Default: the last `days` days.
        days: Period in days if `since` is omitted (default 14, max 365).
        source: Optional source, e.g. "elcom", "esti", "bfe", "swissgrid", "baurecht", "vse".
        category: Optional category filter (partial match, e.g. "Verfügung", "Medienmitteilung").
        limit: Maximum entries (default 40, max 100).
    Returns one entry per document with kind (neu/geändert), source, title, URL and the id for
    get_indexed_document.
    """
    try:
        ts = _parse_since(since, days)
    except ValueError as exc:
        return str(exc)
    con = store.connect_ro()
    if con is None:
        return "The full-text index does not exist yet (weekly crawler has not run)."
    try:
        srcs = _search_sources(source)
        if not srcs:
            return "Unknown or unavailable source. Omit it to cover all sources."
        try:
            items, baseline = store.recent(con, srcs, ts, category, max(1, min(limit, 100)))
        except sqlite3.OperationalError:
            return "The index has no change history yet (the next crawl run migrates it)."
        stand = [
            f"{SOURCE_LABEL[s]}: {store.fmt_time(lr['finished'])}"
            for s in srcs
            if (lr := store.last_run(con, s))
        ]
    finally:
        con.close()
    head = f"Period from {store.fmt_time(ts)}; index state: {', '.join(stand) or 'empty'}"
    note = (
        "\nNote: first crawl of " + ", ".join(SOURCE_LABEL[s] for s in baseline)
        + " lies in this period; those documents are not listed as news."
        if baseline else ""
    )
    if not items:
        return f"No new or changed documents. ({head}){note}"
    out = [f"{len(items)} new/changed document(s). {head}{note}\n"]
    for it in items:
        out.append(
            f"{store.fmt_time(it['fetched_at'])} · {it['kind']} · "
            f"[{SOURCE_LABEL.get(it['source'], it['source'])} · {it['category']}] {it['title']}"
            + (f" ({it['date']})" if it["date"] else "")
            + f"\nid: {it['id']}\nSource: {it['url']}\n"
        )
    return "\n".join(out)


SOURCE_INFO = {
    "elcom": ("Weisungen, Mitteilungen, Verfügungen, Berichte, Stellungnahmen, Newsletter, Medienmitteilungen",
              "search_documents, list_weisungen, list_mitteilungen, list_berichte, list_dokumente, search_faq"),
    "baurecht": ("Kommentare zum kantonalen Baurecht (ZG, LU, NW, SG, TG, AG, GR, OW)",
                 "search_documents, list_baukommentare, get_baukommentar"),
    "esti": ("Weisungen und Mitteilungen des Starkstrominspektorats", "search_documents, list_dokumente"),
    "bfe": ("Ausgewählte BFE-Publikationen, Herkunftsnachweis-FAQ", "search_documents, list_dokumente, search_faq"),
    "swissgrid": ("Systemdienstleistungen, Tarife, Netzanschluss", "search_documents, list_dokumente"),
    "pronovo": ("Herkunftsnachweise, Förderung, FAQ", "search_documents"),
    "edoeb": ("Datenschutz-Merkblätter und Leitfäden", "search_documents"),
    "bacs": ("Cybersicherheit, Meldepflicht kritische Infrastrukturen", "search_documents"),
    "bakom": ("Telekom-Regulierung (Breitband, Fernmeldedienste, Preise)", "search_documents"),
    "endk": ("Stellungnahmen und Publikationen der Energiedirektoren, MuKEn", "search_documents"),
    "energieschweiz": ("Praxisseiten: Ladeinfrastruktur, Gemeinden, Unternehmen, Erneuerbare", "search_documents"),
    "preisueberwacher": ("Gas-, Fernwärme-, Wasser- und Stromtarife, Empfehlungen, FAQ", "search_documents"),
    "metas": ("Messwesen: Elektrizitäts- und Wärmezähler, Ladestationen, Eichung", "search_documents"),
    "bkb": ("Öffentliche Beschaffung: Leitfäden, Empfehlungen, AGB des Bundes", "search_documents"),
    "kbob": ("Bau- und Planerbeschaffung: Leitfäden, Musterverträge, Preisänderungen", "search_documents"),
    "bafu": ("Vollzugshilfen: NISV, Lärm, Boden, Altlasten, UVP, Kältemittel, Wasserkraft", "search_documents"),
    "comcom": ("Netzzugang, Interkonnektion, Glasfaser, Konzessionen, Entscheide", "search_documents"),
    "weko": ("Kartellrecht: Bekanntmachungen, Merkblätter, Submissionsabreden", "search_documents"),
    "vse": ("VSE-Verbandsdokumente (Mitgliederinhalt)", "search_documents"),
}


@mcp.tool(annotations=INDEX_READ_ONLY)
async def quellen_uebersicht() -> str:
    """Overview of all sources: content, number of indexed documents, index state, matching tools.

    Use when: you are unsure which source or tool fits a question, or you need to know how
    current the data is. Takes no arguments. All sources are searchable with
    search_documents; the listed tools are the extra ways in.
    """
    con = store.connect_ro()
    if con is None:
        return "The full-text index does not exist yet (weekly crawler has not run)."
    try:
        counts = {r[0]: r[1] for r in con.execute(
            f"SELECT source, COUNT(*) FROM docs d WHERE 1=1{store.not_hidden(con, 'd')} GROUP BY source")}
        runs = {s: store.last_run(con, s) for s in SOURCE_INFO}
    finally:
        con.close()
    out = ["Sources of Porygon (index is rebuilt weekly; list_* tools of ElCom/ESTI/BFE/Swissgrid read live):\n"]
    for s, (what, tools) in SOURCE_INFO.items():
        if s == "vse" and not EXPOSE_VSE:
            continue
        lr = runs.get(s)
        state = store.fmt_time(lr["finished"]) if lr else "not crawled yet"
        out.append(
            f"- {s} ({SOURCE_LABEL[s]}): {what}\n  {counts.get(s, 0)} documents, index state {state}; tools: {tools}"
        )
    out.append("\nAlso: list_neuigkeiten (new/changed documents), get_indexed_document (full text by id).")
    out.append("Not included: law texts, court decisions.")
    return "\n".join(out)


@mcp.tool(annotations=INDEX_READ_ONLY)
async def get_indexed_document(
    id: str, offset: int = 0, max_chars: int = DEFAULT_MAX_CHARS
) -> str:
    """Return the indexed full text of a document by id (ids come from search_documents).

    Args:
        id: Document id, e.g. "elcom:8Lka4EnFxeem" or "zg:...".
        offset: Character offset to start from (for paging).
        max_chars: Maximum characters to return (default 20000, max 50000).
    The result states the total length and the next offset if more text is available.
    """
    con = store.connect_ro()
    if con is None:
        return "The full-text index does not exist yet (weekly crawler has not run)."
    try:
        try:
            row = con.execute(
                "SELECT source, category, title, url, date, text, fetched_at, ocr FROM docs d WHERE id=?"
                + store.not_hidden(con, "d"),
                (id.strip(),),
            ).fetchone()
        except sqlite3.OperationalError:  # index from before the OCR column existed
            row = con.execute(
                "SELECT source, category, title, url, date, text, fetched_at, 0 AS ocr FROM docs d WHERE id=?"
                + store.not_hidden(con, "d"),
                (id.strip(),),
            ).fetchone()
    finally:
        con.close()
    if not row or (row["source"] == "vse" and not EXPOSE_VSE):
        return f"Document {id!r} not found in the index."
    if not row["text"]:
        return f"{row['title']}: no extractable text (a scanned PDF without a usable OCR result). Open the original: {row['url']}"
    chunk, foot = _page_text(row["text"], offset, max_chars)
    head = (
        f"[{SOURCE_LABEL.get(row['source'], row['source'])} · {row['category']}] {row['title']}\n"
        f"Source: {row['url']}\nIndexed: {store.fmt_time(row['fetched_at'])}\n"
    )
    return f"{head}\n{chunk}\n\n{foot}"


# --------------------------------------------------------------------------- app


class RateLimiter:
    """In-memory sliding window per client (the server runs as one process)."""

    MAX_CLIENTS = 10000  # bounds memory; the oldest entries are dropped first

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = {}

    def _prune(self, client: str, now: float) -> deque:
        q = self.hits.setdefault(client, deque())
        while q and q[0] <= now - self.window:
            q.popleft()
        if len(self.hits) > self.MAX_CLIENTS:
            self.hits.pop(next(iter(self.hits)), None)
        return q

    def blocked(self, client: str) -> float:
        """Seconds until a new hit is allowed (0 = not blocked). Does not count."""
        now = time.monotonic()
        q = self._prune(client, now)
        return max(0.0, q[0] + self.window - now) if len(q) >= self.limit else 0.0

    def hit(self, client: str) -> None:
        now = time.monotonic()
        self._prune(client, now).append(now)


def client_ip(scope) -> str:
    """Client address. Behind the reverse proxy the last X-Forwarded-For entry is the one the proxy
    saw; set TRUST_PROXY=false if the server is reachable directly (the header is spoofable then)."""
    if TRUST_PROXY:
        for name, value in scope["headers"]:
            if name == b"x-forwarded-for" and value.strip():
                return value.decode("latin-1").split(",")[-1].strip()[:64]
    return (scope.get("client") or ("unknown", 0))[0]


PUBLIC_PATHS = frozenset({"/", "/health", "/status"})  # everything else needs a key (deny by default)
calls_log = logging.getLogger("porygon.calls")


class FailureWindow:
    """Global counter of failed authentications per minute. It never locks out valid keys: when the limit is
    exceeded only the failed requests are answered with 429 instead of 401 (cosmetic, it saves work)."""

    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window, self.times = limit, window, deque()

    def record(self) -> None:
        now = time.monotonic()
        self.times.append(now)
        while self.times and self.times[0] <= now - self.window:
            self.times.popleft()

    def tripped(self) -> bool:
        now = time.monotonic()
        while self.times and self.times[0] <= now - self.window:
            self.times.popleft()
        return len(self.times) >= self.limit


async def _read_body(receive, limit: int):
    """Read the whole request body (small JSON); returns (body, replay_receive) or (None, None) if too large."""
    body, more = b"", True
    while more:
        msg = await receive()
        if msg["type"] != "http.request":
            return b"", receive
        body += msg.get("body", b"")
        more = msg.get("more_body", False)
        if len(body) > limit:
            return None, None
    sent = False

    async def replay():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return body, replay


def log_tool_calls(rec: auth.KeyRecord, body: bytes) -> None:
    """One log line per tool call: person, tool name, key id. Never the arguments."""
    try:
        data = json.loads(body)
    except ValueError:
        return
    for msg in data if isinstance(data, list) else [data]:
        if isinstance(msg, dict) and msg.get("method") == "tools/call":
            name = (msg.get("params") or {}).get("name", "?")
            calls_log.info("call user=%s key_id=%s tool=%s", auth.clean(rec.user), auth.clean(rec.key_id), auth.clean(name))


class ApiKeyMiddleware:
    """Pure ASGI middleware, deny by default: only PUBLIC_PATHS skip authentication.

    Keys are checked against the hashes in the key file (and the optional MCP_API_KEY). After a successful
    check each person has an own rate limit (RATE_LIMIT_PER_MIN, HTTP 429 + Retry-After). Failed attempts are
    counted globally (FAILED_AUTH_PER_MINUTE) and never lock out valid keys. The public pages are limited per
    client address. The call log has person, tool and key id only (no arguments).
    """

    def __init__(self, app, keystore: auth.KeyStore):
        self.app = app
        self.keystore = keystore
        self.users = RateLimiter(RATE_LIMIT_PER_MIN, 60)
        self.public = RateLimiter(PUBLIC_RATE_LIMIT_PER_MIN, 60)
        self.failures = FailureWindow(FAILED_AUTH_PER_MINUTE)

    @staticmethod
    async def _too_many(scope, receive, send, wait: float):
        resp = JSONResponse({"error": "Too many requests"}, status_code=429, headers={"Retry-After": str(int(wait) + 1)})
        await resp(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/health":
            return await self.app(scope, receive, send)
        if scope["path"] in PUBLIC_PATHS:
            who = client_ip(scope)
            wait = self.public.blocked(who)
            if wait:
                return await self._too_many(scope, receive, send, wait)
            self.public.hit(who)
            return await self.app(scope, receive, send)

        headers = dict(scope["headers"])
        supplied = headers.get(b"x-api-key", b"").decode("utf-8", "replace")
        authz = headers.get(b"authorization", b"")
        if not supplied and authz[:7].lower() == b"bearer ":
            supplied = authz[7:].strip().decode("utf-8", "replace")
        rec = self.keystore.lookup(supplied)
        if rec is None:
            self.failures.record()
            if self.failures.tripped():
                return await self._too_many(scope, receive, send, 60)
            return await JSONResponse({"error": "Unauthorized"}, status_code=401)(scope, receive, send)
        wait = self.users.blocked(rec.user)
        if wait:
            return await self._too_many(scope, receive, send, wait)
        self.users.hit(rec.user)
        if scope.get("method") == "POST":
            body, replay = await _read_body(receive, MAX_BODY_BYTES)
            if body is None:
                return await JSONResponse({"error": "Request too large"}, status_code=413)(scope, receive, send)
            log_tool_calls(rec, body)
            receive = replay
        await self.app(scope, receive, send)


def build_app():
    try:
        keystore = auth.KeyStore(KEYS_FILE, legacy_key=API_KEY)
    except auth.KeyStoreError as exc:
        raise SystemExit(f"{exc}")
    if not keystore.has_keys():
        raise SystemExit(
            f"No API key: create keys with scripts/keys.py (file {KEYS_FILE}) or set MCP_API_KEY in .env "
            "(see .env.example; VS Code launch config or export the variables)."
        )
    return ApiKeyMiddleware(mcp.streamable_http_app(), keystore)


if __name__ == "__main__":
    app = build_app()
    # Marker for operators and monitors: the app is built (keys loaded, 15 tools) and the listener opens next.
    log.info("porygon ready: listening on %s:%s", HOST, PORT)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
