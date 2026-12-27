"""Smoke test for a running Porygon server (use it as a scheduled monitor).

Checks that every source still parses (i.e. the ElCom page layout did not change).
Exit code 0 = ok, 1 = failure. Config via env: MCP_URL (default http://localhost:8000/mcp),
MCP_API_KEY (required).

    python smoke_test.py
"""

from __future__ import annotations

import os
import re
import sys

import httpx

URL = os.environ.get("MCP_URL", "http://localhost:8000/mcp")
KEY = os.environ.get("MCP_API_KEY", "")
HEADERS = {
    "x-api-key": KEY,
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}

# tool, arguments, minimum number of entries expected ("N ... " first line)
CHECKS = [
    ("list_weisungen", {}, 30),
    ("list_mitteilungen", {}, 40),
    ("list_berichte", {}, 50),
    ("list_berichte", {"category": "Marktberichte"}, 100),
    ("list_dokumente", {"kind": "stellungnahmen"}, 20),
    ("list_dokumente", {"kind": "newsletter"}, 40),
    ("list_dokumente", {"kind": "veranstaltungen"}, 3),
    ("list_dokumente", {"kind": "verfuegungen"}, 300),
    ("list_dokumente", {"kind": "medienmitteilungen"}, 3),
    ("list_dokumente", {"kind": "esti-weisungen"}, 25),
    ("list_dokumente", {"kind": "esti-mitteilungen"}, 100),
    ("list_dokumente", {"kind": "bfe"}, 15),
    ("list_dokumente", {"kind": "swissgrid"}, 10),
    ("search_faq", {}, 60),  # ElCom (44) + BFE Herkunftsnachweis (49)
    ("search_documents", {"query": "Grundversorgung"}, 1),  # needs the weekly index
    ("search_documents", {"query": "Meldepflicht", "source": "bacs"}, 1),
    ("search_documents", {"query": "Datenschutz", "source": "edoeb"}, 1),
    ("search_documents", {"query": "Breitband", "source": "bakom"}, 1),
    ("search_documents", {"query": "Herkunftsnachweise", "source": "pronovo"}, 1),
    ("search_documents", {"query": "EnDK", "source": "endk"}, 1),
    ("search_documents", {"query": "Ladeinfrastruktur", "source": "energieschweiz"}, 1),
    ("search_documents", {"query": "Gas", "source": "preisueberwacher"}, 1),
    ("search_documents", {"query": "Messmittel", "source": "metas"}, 1),
    ("search_documents", {"query": "Beschaffung", "source": "bkb"}, 1),
    ("search_documents", {"query": "Werkvertrag", "source": "kbob"}, 1),
    ("search_documents", {"query": "Hochspannungsleitungen", "source": "bafu"}, 1),
    ("search_documents", {"query": "Interkonnektion", "source": "comcom"}, 1),
    ("search_documents", {"query": "Submissionsabreden", "source": "weko"}, 1),
    ("quellen_uebersicht", {}, 0),  # first line starts with text, so 0 entries parse as ok
    ("list_neuigkeiten", {"since": "01.01.2000"}, 0),  # must answer without error (0 = none yet)
    ("list_baukommentare", {"authority": "Zug"}, 100),
    ("list_baukommentare", {"authority": "Luzern"}, 100),
    ("list_baukommentare", {"authority": "Nidwalden"}, 1),
    ("list_baukommentare", {"authority": "St. Gallen"}, 5),
    ("list_baukommentare", {"authority": "Thurgau"}, 8),
    ("list_baukommentare", {"authority": "Aargau"}, 3),
    ("list_baukommentare", {"authority": "Graub"}, 30),
    ("list_baukommentare", {"authority": "Obwalden"}, 1),
]


def call(client: httpx.Client, rid: int, method: str, params: dict | None = None) -> dict:
    body = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params:
        body["params"] = params
    r = client.post(URL, headers=HEADERS, json=body)
    r.raise_for_status()
    return r.json()["result"]


def main() -> int:
    if not KEY:
        print("MCP_API_KEY is not set")
        return 1
    failures: list[str] = []
    with httpx.Client(timeout=60) as client:
        for i, (tool, args, minimum) in enumerate(CHECKS, 1):
            try:
                text = call(client, i, "tools/call", {"name": tool, "arguments": args})[
                    "content"
                ][0]["text"]
                m = re.match(r"(\d+) ", text)
                n = int(m[1]) if m else 0
                ok = n >= minimum
                print(f"{'OK  ' if ok else 'FAIL'} {tool} {args}: {n} entries (min {minimum})")
                if not ok:
                    failures.append(f"{tool} {args}: {text[:100]!r}")
            except Exception as exc:  # noqa: BLE001
                print(f"FAIL {tool} {args}: {exc}")
                failures.append(f"{tool} {args}: {exc}")
        # one PDF must be readable end to end
        try:
            first = call(client, 99, "tools/call", {"name": "list_weisungen", "arguments": {}})[
                "content"
            ][0]["text"].split("\n")[1]
            number = first.split(" | ")[0]
            text = call(
                client,
                100,
                "tools/call",
                {"name": "get_weisung", "arguments": {"number": number, "max_chars": 500}},
            )["content"][0]["text"]
            ok = "--- Seite 1 ---" in text
            print(f"{'OK  ' if ok else 'FAIL'} get_weisung {number}: PDF text extracted")
            if not ok:
                failures.append(f"get_weisung {number}: {text[:100]!r}")
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL get_weisung: {exc}")
            failures.append(f"get_weisung: {exc}")
    if failures:
        print(f"\n{len(failures)} check(s) failed")
        return 1
    print("\nAll checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
