"""Hide, unhide or erase documents of the Porygon index by id (operator tool).

Run in the crawler container (it holds the writable connection):

    docker compose exec crawler python scripts/hide.py list
    docker compose exec crawler python scripts/hide.py hide <id> [<id> ...] [--reason TEXT] [--purge --yes-really]
    docker compose exec crawler python scripts/hide.py unhide <id> [<id> ...]
    docker compose exec crawler python scripts/hide.py hide-source <source> [--reason TEXT]
    docker compose exec crawler python scripts/hide.py vacuum

- hide: the document disappears from all tool answers. This is NOT erasure: the text stays in the
  database and in backups. Hiding survives new crawls.
- hide --purge --yes-really: erasure from the index: the document and its full-text entries are deleted,
  the full-text index is merged, the file is vacuumed and the WAL truncated, and a tombstone keeps the
  crawler from fetching the document again. Backups taken earlier still contain the text.
- vacuum: only the last step (FTS merge, VACUUM, WAL truncate), to retry if the database was busy.
- hide-source: hides the documents of a source that are stored NOW. Documents indexed later stay visible
  until the command is run again (to stop a source for good, remove it from CRAWL_SOURCES and
  EXPOSE_VSE / the source list as appropriate).
- The reason is optional, keep it generic and never put personal data into it. Only ids and counts are
  printed, never document text.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import store  # noqa: E402


def main(argv: list[str] | None = None, con=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hide")
    h.add_argument("ids", nargs="+")
    h.add_argument("--reason", default="")
    h.add_argument("--purge", action="store_true")
    h.add_argument("--yes-really", action="store_true")
    u = sub.add_parser("unhide")
    u.add_argument("ids", nargs="+")
    hs = sub.add_parser("hide-source")
    hs.add_argument("source")
    hs.add_argument("--reason", default="")
    sub.add_parser("vacuum")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    con = con or store.connect_rw()

    if a.cmd == "hide":
        if a.purge and not a.yes_really:
            print("--purge deletes the documents for good: add --yes-really to confirm", file=sys.stderr)
            return 2
        if a.purge:
            n = store.purge(con, a.ids)
            print(f"erased {n} of {len(a.ids)} documents (backups still contain them)")
        else:
            n = store.hide(con, a.ids, a.reason)
            print(f"hidden {n} of {len(a.ids)} documents")
        return 0 if n else 1
    if a.cmd == "unhide":
        print(f"unhidden {store.unhide(con, a.ids)} of {len(a.ids)} documents")
        return 0
    if a.cmd == "hide-source":
        ids = store.source_ids(con, a.source)
        print(f"hidden {store.hide(con, ids, a.reason)} documents of source {a.source}")
        return 0
    if a.cmd == "vacuum":
        store.vacuum(con)
        print("vacuum done")
        return 0
    rows = con.execute("SELECT id, reason, at FROM hidden ORDER BY at").fetchall()
    print(f"{len(rows)} hidden, {len(store.purged_ids(con))} erased (tombstones)")
    for r in rows:
        print(f"{r['id']}\t{store.fmt_time(r['at'])}\t{r['reason'] or ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
