import asyncio
import time

import pytest

import server


def doc(i, year=2024):
    return server.Document(id=f"x:{i}", number="", year=year, title=f"Title {i}", date="", url=f"https://x.org/{i}.pdf",
                           category="Cat")


@pytest.fixture(autouse=True)
def clean_state():
    server._listing_cache.clear()
    server._listing_notes.clear()
    yield
    server._listing_cache.clear()
    server._listing_notes.clear()


def test_every_tool_is_declared_read_only():
    tools = server.mcp._tool_manager.list_tools()
    assert len(tools) == 15
    for t in tools:
        a = t.annotations
        assert a is not None and a.readOnlyHint is True and a.destructiveHint is False, t.name
    live = {t.name for t in tools if t.annotations.openWorldHint}
    assert "search_documents" not in live and "get_indexed_document" not in live
    assert "list_dokumente" in live and "list_baukommentare" in live


def test_a_failing_year_page_is_reported_and_not_cached_for_an_hour(monkeypatch):
    async def fake_page(url):
        if "esti-mitteilungen/2023" in url:
            raise RuntimeError("down")
        return "/esti-mitteilungen/2024 /esti-mitteilungen/2023"

    async def no_sleep(_):
        return None

    monkeypatch.setattr(server, "_page", fake_page)
    monkeypatch.setattr(server, "parse_pdf_links", lambda *a, **k: [doc(1)])
    monkeypatch.setattr(server.asyncio, "sleep", no_sleep)

    out = asyncio.run(server.list_dokumente("esti-mitteilungen"))
    assert "INCOMPLETE" in out and "ESTI notices of 2023" in out
    assert "x:1" in out
    # cached, but only briefly: it expires after LISTING_RETRY seconds, not LISTING_TTL
    ts, _ = server._listing_cache["esti-mitteilungen"]
    assert time.monotonic() - ts >= server.LISTING_TTL - server.LISTING_RETRY - 1


def test_a_complete_listing_carries_no_note_and_is_cached_normally(monkeypatch):
    async def fake_page(url):
        return "/esti-mitteilungen/2024"

    monkeypatch.setattr(server, "_page", fake_page)
    monkeypatch.setattr(server, "parse_pdf_links", lambda *a, **k: [doc(1)])

    async def no_sleep(_):
        return None

    monkeypatch.setattr(server.asyncio, "sleep", no_sleep)
    out = asyncio.run(server.list_dokumente("esti-mitteilungen"))
    assert "INCOMPLETE" not in out
    ts, _ = server._listing_cache["esti-mitteilungen"]
    assert time.monotonic() - ts < 5


def test_a_failing_building_law_source_is_named_even_when_the_filter_matches_nothing(monkeypatch):
    async def ok():
        return [doc(2)]

    async def boom():
        raise RuntimeError("down")

    monkeypatch.setattr(server, "_zug", boom)
    monkeypatch.setattr(server, "_luzern", ok)
    monkeypatch.setattr(server, "_nw", ok)
    monkeypatch.setattr(server, "_bau_pdf_pages", ok)
    out = asyncio.run(server.list_baukommentare(authority="Zug"))
    assert out.startswith("No commentaries found for these filters.")
    assert "INCOMPLETE" in out and "Zug" in out
