"""VSE (strom.ch) member area: login and document listing for the weekly crawler.

WARNING: Access to VSE member documents is ONLY permitted in agreement with the VSE (Verband
Schweizerischer Elektrizitaetsunternehmen). Do not use this module without the VSE's explicit
permission for automated access and for the intended use (e.g. processing by AI systems). The
login form /de/user/login is listed as Disallow in the VSE robots.txt. The VSE content is
copyrighted; do not publish or pass it on. The module is optional and inactive without
VSE_USER / VSE_PASSWORD.

Credentials come only from the environment (VSE_USER, VSE_PASSWORD) and are never logged.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from html import unescape
from urllib.parse import urljoin, urlparse

import httpx

VSE_HOST = "www.strom.ch"
VSE_BASE = f"https://{VSE_HOST}"
LOGIN_URL = f"{VSE_BASE}/de/user/login"
LIST_URL = f"{VSE_BASE}/de/download?sort_by=publish_date&sort_order=D&page={{page}}"
MAX_PAGES = 300


@dataclass(frozen=True)
class VseItem:
    id: str
    title: str
    category: str  # document type label on the site, e.g. "Fachdokument"
    url: str  # file URL under /system/files/
    date: str  # dd.mm.yyyy from the file name prefix, if present
    members_only: bool


def check_vse_url(url: str) -> str:
    p = urlparse(url)
    if p.scheme != "https" or p.hostname != VSE_HOST or p.port not in (None, 443):
        raise ValueError(f"URL not allowed: {url}")
    return url


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def parse_download_list(html: str) -> list[VseItem]:
    """Parse one page of /de/download (one <article class="c-document ..."> per document)."""
    items: list[VseItem] = []
    for chunk in re.split(r'<article class="c-document\b', html)[1:]:
        chunk = chunk.split("</article>", 1)[0]
        # the download button: /system/files/... (member-only files) or /sites/default/files/... (public)
        fm = re.search(r'<a class="c-button c-button--circle" href="(/(?:system|sites/default)/files/[^"]+)"', chunk)             or re.search(r'href="(/(?:system|sites/default)/files/media/documents/[^"]+)"', chunk)
        tm = re.search(r'class="c-document__title".*?<span[^>]*>(.*?)</span>', chunk, re.S)
        if not fm or not tm:
            continue
        cm = re.search(r'c-field--name-field-document-type[^>]*>(.*?)</a>', chunk, re.S)
        path = unescape(fm.group(1))
        dm = re.search(r"/(\d{4})(\d{2})(\d{2})[-_]", path)
        items.append(
            VseItem(
                id="vse:" + hashlib.sha1(path.encode()).hexdigest()[:10],
                title=_text(tm.group(1)),
                category=_text(cm.group(1)) if cm else "",
                url=urljoin(VSE_BASE, path),
                date=f"{dm[3]}.{dm[2]}.{dm[1]}" if dm else "",
                members_only="Members only" in chunk,
            )
        )
    return items


async def login(client: httpx.AsyncClient, user: str, password: str) -> None:
    """Log in through the Drupal form; raises RuntimeError if it did not work."""
    r = await client.get(LOGIN_URL)
    r.raise_for_status()
    form = re.search(r'(?s)<form[^>]*id="user-login-form".*?</form>', r.text)
    if not form:
        raise RuntimeError("VSE login form not found (page layout changed?)")
    data = {
        m[0]: unescape(m[1])
        for m in re.findall(r'<input[^>]*type="hidden"[^>]*name="([^"]+)"[^>]*value="([^"]*)"', form.group(0))
    }
    data.update({"name": user, "pass": password, "op": "Anmelden"})
    r = await client.post(LOGIN_URL, data=data)
    r.raise_for_status()
    if 'id="user-login-form"' in r.text or "/user/logout" not in r.text:
        raise RuntimeError("VSE login failed (check VSE_USER / VSE_PASSWORD, 2-factor or captcha?)")


async def list_documents(client: httpx.AsyncClient, delay, limit: int | None = None) -> list[VseItem]:
    """Walk /de/download page by page (newest first) until no new documents appear."""
    out: dict[str, VseItem] = {}
    for page in range(MAX_PAGES):
        await delay()
        r = await client.get(LIST_URL.format(page=page))
        r.raise_for_status()
        new = [i for i in parse_download_list(r.text) if i.id not in out]
        if not new:
            break
        out.update({i.id: i for i in new})
        if limit and len(out) >= limit:
            break
    return list(out.values())[: limit or None]
