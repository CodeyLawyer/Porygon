# Open points

Status of the last work on operations and quality. Deliberately not done, or to be watched.

## Functional
- **Default crawl sources with reuse restrictions** (see `SOURCES.md`): enable only after the rights check in
  `docs/legal-gate.md`.
- **Sources removed from the site** are only deleted from the index when a complete listing no longer contains
  them. There is no per-source switch in the crawler (`hide-source` hides what is stored now).
- **Block-page detection** (`crawler.BLOCK_MARKERS`) is a heuristic on short HTML answers: a block page with
  other wording is not recognised, a short legitimate page containing a marker word would be treated as a block.
  The failure ratio is the second line of defence.
- **Thresholds are assumptions**, to be tuned in operation: 50 % listing collapse, 50 % failed documents,
  9 days for `stale`, 3 runs for `degraded`, 20 h alert repeat, retry 24/48/96 h.

## Operations
- **Dependencies have an upper bound (next major), the base image and the exact versions are not pinned**
  (`requirements*.txt`, `python:3.12-slim`); Dependabot proposes updates monthly.
- **The edge proxy's `rate_limit` zones and `request_body` limit** are active on the shared proxy since 06.12.2026
  (zones `porygon_requests`, `porygon_global`; starting values, to be tuned against the access log).
- **A dead crawler container sends no mail**; only the external probe on `/status` notices it.
- **An alert mail that could not be sent is only logged** (SMTP errors); the state in `/status` stays correct.
- **Schema version** is not checked by the server when reading (a newer server against an older index).
- **Restore** has to be tried once on the real host (`deploy/DEPLOY.md`).
- **Personal keys** need a one-time change of the client connections (e.g. Copilot Studio) when moving away from
  the single shared key.

## From the MCP audit (07.12.2026, revision 74887f1; not yet worked off)
- **No tests of the tools and parsers** against recorded pages (no fixtures, no live test, no mutation practice).
- **Fetch client per call** (`_fetch`), no lifespan; tools return plain strings (no output schema).
- **Search results**: a silent `limit` (default 8) and a silent cut of the query to 12 words.
- **Egress**: allowlist in code only; no check of the resolved IP, no DNS pinning.
- **Logging**: plain text, no structured fields, no trace; no ready marker at start-up.
- **Not applicable by design (to be recorded as accepted):** OAuth scopes and metadata, tool namespaces,
  package-registry checks (the project is a Docker image), the Zurich compliance layer.
