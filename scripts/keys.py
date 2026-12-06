"""Manage API keys (one per person). The key file holds only SHA-256 hashes.

    docker compose run --rm --no-deps -v "$PWD/keys:/keys" porygon python scripts/keys.py create <user>
    docker compose run --rm --no-deps -v "$PWD/keys:/keys" porygon python scripts/keys.py revoke <user>
    docker compose run --rm --no-deps -v "$PWD/keys:/keys" porygon python scripts/keys.py list

The plaintext key is printed ONCE by `create`: hand it over securely, never paste it into a chat, ticket or
log. A key that ended up there counts as compromised: revoke it and create a new one. The server picks up
changes of the file without a restart.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import auth  # noqa: E402


def main(argv: list[str] | None = None, path: str | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    path = path or os.environ.get("KEYS_FILE", "/keys/keys.json")
    if not argv or argv[0] not in ("create", "revoke", "list") or (argv[0] != "list" and len(argv) != 2):
        print(__doc__)
        return 2
    store = auth.KeyStore(path)
    try:
        if argv[0] == "create":
            key = store.create(argv[1])
            print(f"Key for {argv[1]} (shown once, hand over securely):\n{key}")
        elif argv[0] == "revoke":
            store.revoke(argv[1])
            print(f"Key of {argv[1]} revoked.")
        else:
            for u in store.list_users():
                print(u)
    except auth.KeyStoreError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
