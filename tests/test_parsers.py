"""The parsers against pages the source sites really served (tests/fixtures, see PROVENANCE.md).

A parser that returns an empty list after a layout change is only caught if something expects a minimum, so every
fixture has one, and a changed layout must end in an error, not in an empty answer.
"""

import asyncio
import gzip
import pathlib

import pytest

import server

FIX = pathlib.Path(__file__).parent / "fixtures"


def page(name: str) -> str:
    return gzip.decompress((FIX / f"{name}.html.gz").read_bytes()).decode("utf-8", "replace")


SWG = server._SWG + "/ancillary-services/as-documents.html"
# name -> (parser applied to the fixture, minimum number of documents; about 70 % of what the page held on 07.12.2026)
CASES = {
    "elcom_weisungen": (lambda h: server.parse_listing(h, server.WEISUNGEN_PAGES[0], True, ""), 30),
    "elcom_medien": (server.parse_medien, 5),
    "esti_weisungen": (lambda h: server.parse_pdf_links(h, server.ESTI_WEISUNGEN, "esti", "ESTI", "Weisung"), 20),
    "bfe_smartgrids": (lambda h: server.parse_bfe_pubdb(h, "BFE · Smart Grids"), 14),
    "swissgrid_as": (lambda h: server.parse_swissgrid(h, SWG, "Systemdienstleistungen"), 4),
    "zug_index": (server.parse_zug_index, 140),
    "luzern_pbg": (lambda h: server.parse_luzern(h, server.LU_BASE + "/Erlaeuterungen_PBG", "Erläuterungen PBG"), 170),
    "nw": (server.parse_nidwalden, 1),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_parser_reads_the_recorded_page(name):
    parse, minimum = CASES[name]
    docs = parse(page(name))
    assert len(docs) >= minimum, f"{name}: {len(docs)} documents, expected at least {minimum}"
    assert len({d.id for d in docs}) == len(docs), "ids must be unique within a page"
    for d in docs:
        assert d.title.strip(), f"empty title: {d}"
        assert d.id and d.url
        assert server._check_url(d.url) == d.url, "a parsed URL must pass the allowlist"


def test_elcom_entries_carry_date_and_year():
    docs = server.parse_listing(page("elcom_weisungen"), server.WEISUNGEN_PAGES[0], True, "")
    dated = [d for d in docs if d.year]
    assert len(dated) >= len(docs) * 0.9
    assert all(1990 < d.year < 2100 for d in dated)
    assert all(d.date for d in dated)


def test_a_page_with_a_changed_layout_ends_in_an_error_not_in_an_empty_list(monkeypatch):
    # The same page with every link destroyed, as after a redesign: the loader must refuse, not report "no directives".
    broken = page("elcom_weisungen").replace("href=", "data-h=")
    assert server.parse_listing(broken, server.WEISUNGEN_PAGES[0], True, "") == []

    async def fake_fetch(url, max_bytes=None):
        return broken.encode("utf-8")

    server._listing_cache.clear()
    monkeypatch.setattr(server, "_fetch", fake_fetch)
    with pytest.raises(RuntimeError, match="layout changed"):
        asyncio.run(server.load_listing())
    server._listing_cache.clear()


def test_the_tool_answers_from_a_recorded_page(monkeypatch):
    async def fake_fetch(url, max_bytes=None):
        return page("elcom_weisungen").encode("utf-8")

    server._listing_cache.clear()
    monkeypatch.setattr(server, "_fetch", fake_fetch)
    out = asyncio.run(server.list_weisungen(year=2026, query=None))
    assert out.splitlines()[0].endswith("directive(s):")
    assert "2026" in out
    server._listing_cache.clear()
