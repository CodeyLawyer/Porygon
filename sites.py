"""Web sites indexed by the weekly crawler (pages found through their sitemap, plus PDF lists).

Each Site selects its pages from the sitemap with include/exclude patterns on the URL path.
These sources are searched with search_documents / get_indexed_document (no live list tools).
Approved sources and their usage notes: see SOURCES.md.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import unquote, urljoin, urlparse


@dataclass(frozen=True)
class Site:
    key: str  # source name in the index
    label: str  # shown in results
    host: str
    sitemaps: tuple[str, ...] = ()
    include: str = ""  # regex on the URL path; empty = everything
    exclude: str = ""
    pdfs: bool = False  # also index PDFs linked from the selected pages (same allowlisted hosts)
    pdf_pages: tuple[tuple[str, str], ...] = ()  # (category, page url) lists of PDFs, no sitemap
    max_pages: int = 400


SITES: dict[str, Site] = {
    "pronovo": Site(
        key="pronovo", label="Pronovo", host="pronovo.ch",
        sitemaps=("https://pronovo.ch/page-sitemap1.xml", "https://pronovo.ch/page-sitemap2.xml"),
        include=r"^/de/",  # documents under /downloads are disallowed by robots.txt: pages only
        # Listed in the sitemap, but the site itself answers HTTP 500 (WordPress error) since at least 09.12.2026.
        # Remove this line once the page works again.
        exclude=r"/erneuerbare-treib-und-brennstoffe-bt/dokumente-branchenanlaesse/?$",
    ),
    "edoeb": Site(
        key="edoeb", label="EDÖB", host="www.edoeb.admin.ch",
        sitemaps=("https://www.edoeb.admin.ch/sitemap/de.xml",),
        include=r"merkblatt|leitfaden|faq|7-fragen|datenschutz|cookie|data-breach|checkliste|"
                r"forschung|vereine|arbeitgeber|ki-und|hilfsmittel|bearbeitung|privatwirtschaft|"
                r"bundesorgane|auskunft|rechtsgrundlagen",
        exclude=r"medienmitteilung|arbeiten-beim|stellen|kontakt|overview|impressum|untersuchung-gegen|"
                r"gaestelisten|taetigkeitsbericht|datenschutztag|besuch|treffen|covid|coronavirus|"
                r"zollpolizei|schuetzenvereine|add-conti|wirtschaftsauskunftei|schengen|"
                r"/\d{6,8}-(?!.*(merkblatt|leitfaden|erlaeuterungen))",
        pdfs=True,
    ),
    "bacs": Site(
        key="bacs", label="BACS", host="www.bacs.admin.ch",
        sitemaps=("https://www.bacs.admin.ch/sitemap/de.xml",),
        include=r"meldepflicht|ransomware|schwachstellen-management|ikt-minimalstandard|"
                r"informationssicherheit-des-bundes|cyberangriff-wie|empfehlungen-fuer|e-mail-vorlage|"
                r"lageberichte|melden-einer|kmu|checkliste|leitfaden|merkblatt|isg|kritische",
        exclude=r"halbjahresbericht|phishing|warnung|update-der|statistik-schwachstellen|ruag|xplain|"
                r"kryptowallet|paypal|vignette|ahv|anlass|schwachstelle-in|zero-day|verwundbarkeit|"
                r"sicherheitsupdate|trojaner|telefonanrufe|vorsicht|delegierter|awareness|explorer|drucker|"
                r"sigred|pulse-secure|betruegerisch|patches|-event-",
        pdfs=True,
    ),
    "bakom": Site(
        key="bakom", label="BAKOM", host="www.bakom.admin.ch",
        sitemaps=("https://www.bakom.admin.ch/sitemap/de.xml",),
        include=r"fernmelde|telekom|fmg|fdv|rufnummer|nummerier|mobilfunk|breitband|glasfaser|netzneutral|"
                r"roaming|interkonnektion|universaldienst|notruf|kundenschutz|schlichtung|ombudscom|"
                r"internet|domain|anbieter|preise-fuer|faq|fragen-und-antworten|marktbeobachtung|"
                r"konzessionierung|zugang|infrastruktur",
        exclude=r"radio|fernseh|tv-|srg|dab|presse|film|programm|medien|billag|serafe|abgabe|gebuehr|"
                r"funkanlagen|amateurfunk|seefunk|schiff|kurs|ukw|sb25|tpdata|sprache|frequenz|telex|x121|governance",
    ),
}

SITES["energieschweiz"] = Site(
    key="energieschweiz", label="EnergieSchweiz", host="www.energieschweiz.ch",
    sitemaps=("https://www.energieschweiz.ch/sitemap-0.xml",),
    include=r"^/(ladeinfrastruktur|gemeinden|unternehmen|erneuerbare-energien|tools)(/|$)",
    exclude=r"roadmap-elektromobilitaet|/stories|podcasts|fahr-mit-dem-strom|geschaeftsbericht|"
            r"veranstaltungen|agenda",
)

ENDK_PUBLIKATIONEN = "https://endk.ch/publikationen/"
ENDK_MUKEN = "https://energiehub-gebaeude.ch/energiepolitik-der-kantone/muken-2025/"
SITES["endk"] = Site(
    key="endk", label="EnDK", host="endk.ch",
    pdf_pages=(
        ("Publikationen und Stellungnahmen", ENDK_PUBLIKATIONEN),
        ("MuKEn 2025", ENDK_MUKEN),
    ),
)

EXTRA_HOSTS = {"pronovo.ch", "www.edoeb.admin.ch", "www.bacs.admin.ch", "www.bakom.admin.ch",
               "endk.ch", "energiehub-gebaeude.ch", "www.energieschweiz.ch"}

_LOC_RE = re.compile(r"<loc>([^<]+)</loc>")
_LINK_RE = re.compile(r'<a\b[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_PDF_RE = re.compile(r"\.pdf(?:$|[?#])", re.I)


def doc_id(key: str, url: str) -> str:
    p = urlparse(url)
    return f"{key}:" + hashlib.sha1((p.hostname + p.path).encode()).hexdigest()[:10]


def select_pages(site: Site, sitemap_xml: str) -> list[str]:
    inc = re.compile(site.include, re.I) if site.include else None
    exc = re.compile(site.exclude, re.I) if site.exclude else None
    out = []
    for url in _LOC_RE.findall(sitemap_xml):
        url = unescape(url)
        if url.endswith(".xml") or urlparse(url).hostname != site.host:
            continue
        path = urlparse(url).path
        if inc and not inc.search(path):
            continue
        if exc and exc.search(path):
            continue
        out.append(url)
    return out


def sitemap_children(xml: str) -> list[str]:
    return [u for u in (unescape(x) for x in _LOC_RE.findall(xml)) if u.endswith(".xml")]


def page_title(html: str) -> str:
    for pat in (r"<h1[^>]*>(.*?)</h1>", r"<title>(.*?)</title>"):
        m = re.search(pat, html, re.S | re.I)
        if m:
            t = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip()
            if t:
                return t
    return ""


def title_from_filename(url: str) -> str:
    name = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    name = re.sub(r"\.pdf$", "", name, flags=re.I)
    name = re.sub(r"^\d{6,8}[_-]", "", name)
    return re.sub(r"\s+", " ", re.sub(r"[_-]+", " ", name)).strip()


def pdf_links(html: str, page_url: str) -> list[tuple[str, str]]:
    """(title, absolute url) for every PDF link on a page; title from the link text or file name."""
    seen, out = set(), []
    for href, label in _LINK_RE.findall(html):
        href = unescape(href)
        if not _PDF_RE.search(href):
            continue
        url = urljoin(page_url, href)
        if url in seen:
            continue
        seen.add(url)
        text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", label))).strip()
        out.append((text or title_from_filename(url), url))
    return out
