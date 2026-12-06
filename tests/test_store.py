import sqlite3

import store
from conftest import add_doc, add_run

H = 3600.0


def test_hidden_documents_are_excluded_everywhere(con):
    add_doc(con, "a", title="Visible thing", text="needle visible")
    add_doc(con, "b", title="Hidden thing", text="needle hidden")
    assert {h.id for h in store.search(con, "needle", ["elcom"])} == {"a", "b"}
    assert store.hide(con, ["b", "missing"], "test") == 1
    assert {h.id for h in store.search(con, "needle", ["elcom"])} == {"a"}
    items, _ = store.recent(con, ["elcom"], 0)
    assert all(i["id"] != "b" for i in items)
    assert store.unhide(con, ["b"]) == 1
    assert {h.id for h in store.search(con, "needle", ["elcom"])} == {"a", "b"}


def test_purge_removes_text_from_the_database_files_and_leaves_a_tombstone(tmp_path):
    path = str(tmp_path / "p.db")
    c = store.connect_rw(path)
    add_doc(c, "gone", text="zebrafruitcake unique secret word")
    add_doc(c, "stays", text="harmless")
    assert store.purge(c, ["gone"]) == 1
    assert store.purged_ids(c) == {"gone"}
    assert c.execute("SELECT COUNT(*) FROM docs").fetchone()[0] == 1
    c.close()
    for suffix in ("", "-wal"):
        try:
            data = open(path + suffix, "rb").read()
        except FileNotFoundError:
            continue
        assert b"zebrafruitcake" not in data, suffix


def test_data_status_states(con):
    now = 10_000_000.0
    assert store.data_status(None, 9) == "nodata"
    assert store.data_status(con, 9, now) == "nodata"
    add_run(con, "a", 1, now - 2 * 86400)
    assert store.data_status(con, 9, now) == "ok"
    add_run(con, "b", 1, now - 20 * 86400)
    assert store.data_status(con, 9, now) == "stale"
    add_run(con, "b", 1, now - 86400)
    con.execute("INSERT INTO alerts(source, first_sent, last_sent, note, resolved) VALUES ('a#docs',1,1,'x',0)")
    assert store.data_status(con, 9, now) == "degraded"
    con.execute("INSERT INTO alerts(source, first_sent, last_sent, note, resolved) VALUES ('b',1,1,'x',0)")
    assert store.data_status(con, 9, now) == "failed"
    con.execute("UPDATE alerts SET resolved=1")
    assert store.data_status(con, 9, now) == "ok"


def test_test_runs_do_not_count(con):
    add_run(con, "a", 0, 5_000_000.0, note=store.TEST_RUN_NOTE)
    assert store.data_status(con, 9, 5_000_100.0) == "nodata"
    assert store.failure_streak(con, "a")[0] == 0


def test_failure_streak_counts_since_last_success(con):
    add_run(con, "a", 1, 1000.0)
    add_run(con, "a", 0, 2000.0, note="boom")
    add_run(con, "a", 0, 3000.0, note="boom")
    assert store.failure_streak(con, "a") == (2, 3000.0)
    add_run(con, "a", 1, 4000.0)
    assert store.failure_streak(con, "a")[0] == 0


def test_doc_failures_persist_then_heal(con):
    for i in range(3):
        store.record_doc_failure(con, "d1", "a", "https://x/1", "HTTP 404", 100.0 + i)
        store.record_doc_failure(con, "d2", "a", "https://x/2", "HTTP 404", 100.0 + i)
    assert len(store.persistent_failures(con, "a")) == 2
    store.record_doc_failure(con, "d1", "a", "https://x/1", "HTTP 404", 200.0)
    store.clear_healed_failures(con, "a", 200.0)  # d2 did not fail in the newest run
    assert [r["id"] for r in store.persistent_failures(con, "a")] == ["d1"]


def test_robots_acked_ignores_transient_states(con):
    for host, state in (("a", "abc"), ("b", "status:404"), ("c", "status:503"), ("d", "unreachable")):
        con.execute("INSERT INTO robots(host, hash, changed) VALUES (?,?,0)", (host, state))
    assert store.robots_acked(con) == {"a": "abc", "b": "status:404"}


def test_old_database_without_hidden_table_still_searches(tmp_path):
    path = str(tmp_path / "old.db")
    c = store.connect_rw(path)
    add_doc(c, "a", text="needle")
    c.execute("DROP TABLE hidden")
    c.commit()
    assert store.not_hidden(c) == ""
    assert [h.id for h in store.search(c, "needle", ["elcom"])] == ["a"]
    c.close()
