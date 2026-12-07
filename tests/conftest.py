"""Test setup: environment before the modules are imported, helper fixtures."""

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PORYGON_DB", os.path.join(tempfile.mkdtemp(), "import-time.db"))
os.environ.setdefault("MCP_API_KEY", "test-key-not-a-secret")
os.environ["KEYS_FILE"] = os.path.join(tempfile.mkdtemp(), "keys.json")
os.environ["RESOLVE_CHECK"] = "0"  # no real DNS in tests; tests of the check switch it on themselves

import pytest  # noqa: E402

import store  # noqa: E402


@pytest.fixture
def con(tmp_path):
    c = store.connect_rw(str(tmp_path / "t.db"))
    yield c
    c.close()


def add_doc(con, doc_id="d1", source="elcom", title="Title", text="alpha beta", now=1_000_000.0):
    con.execute(
        "INSERT INTO docs(id, source, category, title, url, date, text, content_hash, fetched_at, seen_at, ocr, first_seen)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,0,?)",
        (doc_id, source, "Cat", title, f"https://example.org/{doc_id}.pdf", "", text, "h", now, now, now),
    )
    con.commit()


def add_run(con, source, ok, finished, listed=50, failed=0, note=""):
    con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
                (source, finished - 60, finished, ok, listed, 0, 0, failed, note))
    con.commit()
