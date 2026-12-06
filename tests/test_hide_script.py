import importlib.util
import os

import store
from conftest import ROOT, add_doc


def load():
    spec = importlib.util.spec_from_file_location("hide_script", os.path.join(ROOT, "scripts", "hide.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hide_list_unhide_and_purge_needs_confirmation(con, capsys):
    hide = load()
    add_doc(con, "a", text="needle")
    assert hide.main(["hide", "a", "--reason", "request"], con) == 0
    assert [h.id for h in store.search(con, "needle", ["elcom"])] == []
    hide.main(["list"], con)
    assert "a" in capsys.readouterr().out
    assert hide.main(["unhide", "a"], con) == 0
    assert [h.id for h in store.search(con, "needle", ["elcom"])] == ["a"]
    assert hide.main(["hide", "a", "--purge"], con) == 2  # --yes-really missing: nothing deleted
    assert con.execute("SELECT COUNT(*) FROM docs").fetchone()[0] == 1
    assert hide.main(["hide", "a", "--purge", "--yes-really"], con) == 0
    assert con.execute("SELECT COUNT(*) FROM docs").fetchone()[0] == 0
    assert "a" in store.purged_ids(con)


def test_hide_source(con):
    hide = load()
    add_doc(con, "a", source="vse")
    add_doc(con, "b", source="elcom")
    hide.main(["hide-source", "vse"], con)
    assert {r[0] for r in con.execute("SELECT id FROM hidden")} == {"a"}


def test_output_has_no_document_text(con, capsys):
    hide = load()
    add_doc(con, "a", text="very confidential sentence")
    hide.main(["hide", "a"], con)
    hide.main(["list"], con)
    assert "confidential" not in capsys.readouterr().out
