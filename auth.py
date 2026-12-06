"""API keys: one key per person, stored only as SHA-256 hashes.

`keys.json` (default /keys/keys.json, mounted read-only into the server) holds entries
{"user", "key_id", "hash", "created"}; the plaintext key is shown once when it is created
(scripts/keys.py) and never stored. The server re-reads the file when it changes (no restart for
create / revoke). Optional fallback: the single key from MCP_API_KEY (user "legacy"), so that an existing
deployment keeps working until every person has an own key; it is hashed in memory only.

Keys are 43 URL-safe characters (256 bit), so a plain SHA-256 is sufficient (no password hashing needed).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import NamedTuple, Optional

USER_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")


class KeyRecord(NamedTuple):
    user: str
    key_id: str


class KeyStoreError(RuntimeError):
    pass


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()


class KeyStore:
    def __init__(self, path: str | os.PathLike | None, legacy_key: str = "") -> None:
        self.path = Path(path) if path else None
        self._legacy = hash_key(legacy_key) if legacy_key else ""
        self._entries: list[dict] = []
        self._sig: Optional[tuple[int, int]] = None
        self._refresh(initial=True)

    # -- reading ------------------------------------------------------------------------------
    def _signature(self) -> Optional[tuple[int, int]]:
        try:
            st = self.path.stat() if self.path else None
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size) if st else None

    def _refresh(self, initial: bool = False) -> None:
        sig = self._signature()
        if sig == self._sig and not initial:
            return
        self._sig = sig
        if sig is None:  # no file: only the legacy key (if any)
            self._entries = []
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            entries = data["keys"]
            for e in entries:
                if not (USER_RE.match(e["user"]) and re.fullmatch(r"[0-9a-f]{64}", e["hash"]) and e["key_id"]):
                    raise ValueError("bad entry")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if initial:
                raise KeyStoreError(f"{self.path} is not a valid key file ({type(exc).__name__})") from None
            return  # a broken edit while running: keep the last good state
        self._entries = entries

    def has_keys(self) -> bool:
        self._refresh()
        return bool(self._entries or self._legacy)

    def lookup(self, key: str | None) -> Optional[KeyRecord]:
        """Constant-time comparison against every stored hash (no early exit)."""
        self._refresh()
        if not key:
            return None
        candidate = hash_key(key)
        found: Optional[KeyRecord] = None
        for e in self._entries:
            if hmac.compare_digest(e["hash"], candidate) and found is None:
                found = KeyRecord(e["user"], e["key_id"])
        if self._legacy and hmac.compare_digest(self._legacy, candidate) and found is None:
            found = KeyRecord("legacy", "legacy")
        return found

    def list_users(self) -> list[str]:
        self._refresh()
        return [e["user"] for e in self._entries] + (["legacy (MCP_API_KEY)"] if self._legacy else [])

    # -- writing (scripts/keys.py) ------------------------------------------------------------
    def _write(self, entries: list[dict]) -> None:
        assert self.path is not None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".keys-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"keys": entries}, f, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)  # atomic: the server never sees a half-written file
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def create(self, user: str) -> str:
        """New key for a person. Returns the plaintext key; it is not stored anywhere."""
        if not USER_RE.match(user):
            raise KeyStoreError("user name: 1-40 characters from A-Z a-z 0-9 . _ -")
        self._refresh()
        if any(e["user"] == user for e in self._entries):
            raise KeyStoreError(f"user {user!r} already has a key (revoke it first)")
        key = secrets.token_urlsafe(32)
        entry = {"user": user, "key_id": secrets.token_hex(4), "hash": hash_key(key),
                 "created": time.strftime("%Y-%m-%d")}
        self._write(self._entries + [entry])
        self._refresh()
        return key

    def revoke(self, user: str) -> None:
        self._refresh()
        kept = [e for e in self._entries if e["user"] != user]
        if len(kept) == len(self._entries):
            raise KeyStoreError(f"no key for user {user!r}")
        self._write(kept)
        self._refresh()


def clean(value: object, limit: int = 60) -> str:
    """Log-safe text: printable ASCII only, no line breaks."""
    return re.sub(r"[^A-Za-z0-9._:/-]", "?", str(value))[:limit]
