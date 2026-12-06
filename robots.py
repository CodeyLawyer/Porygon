"""robots.txt matcher following RFC 9309 (instead of the standard library parser).

- groups of `User-agent` lines; a group applies when its agent is `*` (fallback) or occurs in our product token
  (case-insensitive); several groups of the same agent are merged; the most specific agent wins
- `Allow` / `Disallow` patterns with `*` (any characters) and a trailing `$` (end of the URL)
- the longest matching pattern wins, `Allow` wins a tie, no match means allowed, empty `Disallow` allows all
- the path including the query string is matched; percent-encoding is compared in decoded form
- at most 500 KiB are parsed (RFC 9309), longer files are cut
- matching is done without regular expressions: the pattern is split at `*` and the literal parts are
  searched one after the other (greedy, left to right), so the run time is bounded and a hostile robots.txt
  cannot cause catastrophic backtracking
"""

from __future__ import annotations

from urllib.parse import unquote, urlsplit

MAX_CHARS = 512 * 1024


def _compile(pattern: str) -> tuple[tuple[str, ...], bool]:
    """(literal parts between the `*`, anchored at the end by `$`)."""
    pattern = unquote(pattern)
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    return tuple(pattern.split("*")), anchored


def _match(parts: tuple[str, ...], anchored: bool, target: str) -> bool:
    if not target.startswith(parts[0]):
        return False
    pos = len(parts[0])
    if len(parts) == 1:
        return target == parts[0] if anchored else True
    for mid in parts[1:-1]:
        i = target.find(mid, pos)
        if i < 0:
            return False
        pos = i + len(mid)
    last = parts[-1]
    if anchored:
        return len(target) - len(last) >= pos and target.endswith(last)
    return target.find(last, pos) >= 0


class Robots:
    def __init__(self, text: str = "", agent: str = "*", disallow_all: bool = False) -> None:
        self._all = disallow_all
        self._rules: list[tuple[int, bool, tuple[str, ...], bool]] = []  # (specificity, allow, parts, anchored)
        if not disallow_all:
            self._parse(text[:MAX_CHARS], agent.lower())

    @classmethod
    def deny_everything(cls) -> "Robots":
        return cls(disallow_all=True)

    def _parse(self, text: str, token: str) -> None:
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        in_rules = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (x.strip() for x in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if in_rules:  # a new group starts
                    groups.append((agents, rules))
                    agents, rules, in_rules = [], [], False
                agents.append(value.lower())
            elif key in ("allow", "disallow"):
                in_rules = True
                if agents:
                    rules.append((key == "allow", value))
        if agents:
            groups.append((agents, rules))

        def specificity(agent: str) -> int:
            if agent == "*":
                return 0
            return len(agent) if agent and agent in token else -1

        best = max((max(specificity(a) for a in ag) for ag, _ in groups), default=-1)
        if best < 0:
            return  # no group for us: everything is allowed
        for ag, rs in groups:
            if max(specificity(a) for a in ag) != best:
                continue
            for allow, pat in rs:
                if pat == "":
                    continue  # empty Disallow/Allow: no restriction from this line
                self._rules.append((len(pat), allow, *_compile(pat)))

    def allowed(self, url_or_path: str) -> bool:
        if self._all:
            return False
        parts = urlsplit(url_or_path)
        target = unquote((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
        winner: tuple[int, bool] | None = None
        for spec, allow, parts, anchored in self._rules:
            if _match(parts, anchored, target) and (winner is None or spec > winner[0] or (spec == winner[0] and allow)):
                winner = (spec, allow)
        return True if winner is None else winner[1]
