import asyncio
import hashlib
import time

import httpx
import pytest

import crawler
import store
from conftest import add_doc, add_run

H = 3600.0


# ---------------------------------------------------------------- evaluation of a run
def stats(listed, failed=0, **kw):
    return {"listed": listed, "fetched": 0, "unchanged": 0, "failed": failed, **kw}


def test_empty_listing_is_not_a_success():
    assert crawler.evaluate(stats(0), None, None)


def test_test_runs_are_never_judged():
    assert crawler.evaluate(stats(0), None, 5) == ""


def test_more_than_half_failed_is_a_failure_but_few_are_not():
    assert crawler.evaluate(stats(40, 30), 40, None)
    assert crawler.evaluate(stats(40, 3), 40, None) == ""
    assert crawler.evaluate(stats(5, 5), 5, None) == ""  # too small for a ratio


def test_collapsed_listing_is_a_failure():
    assert crawler.evaluate(stats(15, collapsed=True), 40, None)


class FakeHttp:
    async def allowed(self, url):
        return True

    async def get(self, *a, **k):
        raise ValueError("simulated failure")


def targets(n):
    return [crawler.Target(f"t{i}", "Cat", f"T{i}", f"https://example.org/{i}.pdf") for i in range(n)]


def test_collapsed_listing_does_not_purge_the_index(con):
    add_doc(con, "old", source="s")
    con.execute("UPDATE docs SET seen_at=1")
    con.commit()
    st = asyncio.run(crawler.crawl_source(con, "s", targets(10), FakeHttp(), prev_listed=100))
    assert st.get("collapsed") is True
    assert con.execute("SELECT COUNT(*) FROM docs WHERE id='old'").fetchone()[0] == 1


def test_normal_listing_purges_documents_that_are_gone(con):
    add_doc(con, "old", source="s")
    con.execute("UPDATE docs SET seen_at=1")
    con.commit()
    st = asyncio.run(crawler.crawl_source(con, "s", targets(10), FakeHttp(), prev_listed=None))
    assert not st.get("collapsed")
    assert con.execute("SELECT COUNT(*) FROM docs WHERE id='old'").fetchone()[0] == 0


def test_erased_documents_are_not_fetched_again(con):
    add_doc(con, "t1", source="s")
    store.purge(con, ["t1"])
    st = asyncio.run(crawler.crawl_source(con, "s", targets(3), FakeHttp()))
    assert st["failed"] == 2  # t0 and t2 only


def test_single_document_failures_are_recorded_and_heal(con):
    asyncio.run(crawler.crawl_source(con, "s", targets(3), FakeHttp()))
    assert con.execute("SELECT COUNT(*) FROM doc_failures").fetchone()[0] == 3
    asyncio.run(crawler.crawl_source(con, "s", targets(1), FakeHttp()))  # t1, t2 are no longer listed
    assert con.execute("SELECT COUNT(*) FROM doc_failures").fetchone()[0] == 1


# ---------------------------------------------------------------- schedule
def test_window_is_fixed_per_pass_so_late_sources_still_run(con):
    add_run(con, "late", 1, time.time() - 8 * 86400)
    assert crawler.should_run(con, "late", windows=(True, True))
    assert not crawler.should_run(con, "late", windows=(False, False))


def test_never_run_source_starts_immediately(con):
    assert crawler.should_run(con, "new", windows=(False, False))


def test_failed_source_uses_backoff_not_every_20_minutes(con):
    now = time.time()
    add_run(con, "c", 0, now - 3 * H, note="boom")
    assert not crawler.should_run(con, "c", now, windows=(True, True))  # too early (24 h)
    add_run(con, "c", 0, now - 2 * H, note="boom")  # second failure: wait 48 h
    assert not crawler.should_run(con, "c", now + 30 * H, windows=(True, True))
    assert crawler.should_run(con, "c", now + 50 * H, windows=(True, True))
    assert not crawler.should_run(con, "c", now + 50 * H, windows=(True, False))  # outside the retry hour


def test_weekday_window(monkeypatch):
    monkeypatch.setattr(crawler, "CRAWL_HOUR", 3)
    monkeypatch.setattr(crawler, "CRAWL_WEEKDAY", 6)
    sunday_3 = time.mktime((2026, 12, 6, 3, 30, 0, 0, 0, -1))
    monday_3 = time.mktime((2026, 12, 7, 3, 30, 0, 0, 0, -1))
    assert crawler.windows_at(sunday_3) == (True, True)
    assert crawler.windows_at(monday_3) == (False, True)


# ---------------------------------------------------------------- lock
def test_lock_refuses_a_second_crawler(tmp_path):
    path = str(tmp_path / "crawler.lock")
    with crawler.crawl_lock(path):
        with pytest.raises(crawler.LockBusy):
            with crawler.crawl_lock(path):
                pass
    with crawler.crawl_lock(path):  # released again
        pass


# ---------------------------------------------------------------- block pages
def test_block_pages_are_recognised_but_documents_are_not():
    assert crawler.blocked_page(b"<html><title>Just a moment...</title></html>")
    assert crawler.blocked_page(b"<html>Please solve the CAPTCHA</html>")
    assert not crawler.blocked_page(b"%PDF-1.7 captcha")
    assert not crawler.blocked_page(b"<html>" + b"x" * 40000 + b"captcha</html>")  # long page: real content
    assert not crawler.blocked_page(b"<html>normal page</html>")


# ---------------------------------------------------------------- robots.txt handling
def polite(handler, ack):
    crawler.DELAY = 0.0
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return crawler.Polite(client, lambda u: u, robots_ack=ack)


ROBOTS = b"User-agent: *\nDisallow: /private\n"


def ok_handler(request):
    return httpx.Response(200, content=ROBOTS)


def test_first_sighting_is_accepted_and_rules_are_honoured():
    p = polite(ok_handler, {})
    assert asyncio.run(p.allowed("https://x.org/open/a.pdf")) is True
    assert asyncio.run(p.allowed("https://x.org/private/a.pdf")) is False
    assert p.robots_state["x.org"] == hashlib.sha256(ROBOTS).hexdigest()


def test_unchanged_robots_passes():
    p = polite(ok_handler, {"x.org": hashlib.sha256(ROBOTS).hexdigest()})
    assert asyncio.run(p.allowed("https://x.org/open")) is True


def test_changed_robots_stops_the_run_until_acknowledged():
    p = polite(ok_handler, {"x.org": "an-older-hash"})
    with pytest.raises(crawler.RobotsChanged):
        asyncio.run(p.allowed("https://x.org/open"))
    assert issubclass(crawler.RobotsChanged, crawler.Abort)


def test_server_error_means_disallow_all_without_needing_an_ack():
    p = polite(lambda r: httpx.Response(503), {"x.org": "some-hash"})
    assert asyncio.run(p.allowed("https://x.org/open")) is False


def test_missing_robots_txt_allows_everything():
    p = polite(lambda r: httpx.Response(404), {})
    assert asyncio.run(p.allowed("https://x.org/anything")) is True


def test_unreachable_robots_means_disallow_all():
    def boom(request):
        raise httpx.ConnectError("down")

    p = polite(boom, {})
    assert asyncio.run(p.allowed("https://x.org/open")) is False


def test_check_robots_stores_only_new_hosts(con):
    class P:
        robots_state = {"new.org": "h1", "old.org": "changed-state"}

    con.execute("INSERT INTO robots(host, hash, changed) VALUES ('old.org','acked',0)")
    crawler.check_robots(con, P)
    assert store.robots_acked(con) == {"new.org": "h1", "old.org": "acked"}


# ---------------------------------------------------------------- degraded
def test_persistent_document_failures_give_one_summary_per_window(con, monkeypatch):
    import alert

    sent = []
    monkeypatch.setattr(alert, "_send", lambda s, b: sent.append(s) or True)
    monkeypatch.setattr(alert, "configured", lambda: True)
    for i in range(3):
        store.record_doc_failure(con, "d1", "a", "https://x/1.pdf", "HTTP 404", 100.0 + i)
    crawler.degraded_check(con, "a", {})
    crawler.degraded_check(con, "a", {})
    assert len(sent) == 1 and "defective" in sent[0]
    con.execute("DELETE FROM doc_failures")
    crawler.degraded_check(con, "a", {})
    assert len(sent) == 1  # closed quietly
    assert store.data_status(con, 9) == "nodata"  # and no open alert remains
