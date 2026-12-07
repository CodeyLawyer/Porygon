# MCP audit of 07.12.2026

Audit of this server against the catalogue of [mcp-audit-skill](https://github.com/malkreide/mcp-audit-skill)
(version 3.4.0, 120 checks, 82 of them applicable to this profile), at revision `74887f1`. The checks were run by
reviewing agents against the code and configuration only; nothing was tested against the live system, and the
results were spot-checked, not re-done. Profile: Streamable HTTP, stateless, API key, read-only tools, public
documents, Docker, MCP specification `2025-11-25` (inferred from the code).

Result: 8 pass, 37 partial, 30 fail, 7 not verified. The catalogue is written for a wider range of servers, so part
of the findings do not fit this one. What was done and decided:

## Done
- **Incomplete listings are reported** (a failing sub-source is named in the answer; an incomplete list is cached
  for 60 s, not an hour).
- **Tool annotations**: all 15 tools are read-only; the 11 live tools are open-world, the 4 index tools are not.
- **Dependencies** have an upper bound (next major); `starlette` is declared.
- **CI**: `pipefail` in all steps, a secret scan of the whole history (gitleaks, fixed version and checksum; two
  documentation placeholders are listed in `.gitleaksignore` with the reason).
- **Parsers are tested against recorded pages** (`tests/fixtures`, `PROVENANCE.md`): minimum counts, unique ids,
  allowlisted URLs, and a changed layout must end in an error, not in an empty list.
- **Egress**: besides the host allowlist, a host must resolve to public addresses only; policy violations have their
  own error type (`UrlNotAllowed`), distinct from resolver and network failures.
- **One HTTP client** (connection pool) for the live tools. No FastMCP lifespan is used: in stateless mode the SDK
  would run it for every request.
- **Logging**: optional JSON lines (`LOG_FORMAT=json`), the exception type in the warnings, a start-up marker.
- **Stale texts** corrected (source list, OCR remarks).

## Accepted, or not applicable by design (decided 07.12.2026, to be reviewed with each major change)
| Check(s) | Why it is not worked off |
|---|---|
| SEC-002, SEC-003, SEC-026 (OAuth: audience, scopes, protected-resource metadata, client registration) | The server uses opaque API keys, not OAuth. All tools read public documents, so per-tool scopes would not separate anything. Revisit if a non-public source or a write tool is added. |
| SEC-014 (tool allow-list per role) | Same reason: every key holder may use all 15 read-only tools. |
| SEC-022 (tool namespaces, hash snapshot of tool definitions) | One server in one deployment; names do not collide. The tool list is covered by the annotation test. |
| ARCH-011, IDENT-001 to IDENT-007, DEP (registry parts), OPS-006 | The project is a Docker image deployed from CI artifacts, not a package on a registry: no `pyproject.toml`, no published version, no format gate. The version is the Git revision (image tag). |
| CH-001 to CH-008 | The Zurich compliance layer applies to the City of Zurich contexts. Data protection for this deployment is assessed separately by the responsible department (`docs/legal-gate.md`). |
| SCALE-002, SCALE-003, SCALE-007, SCALE-009 | Single instance, stateless, JSON responses: no sessions to keep or resume, no sticky routing needed. |

## Open (see `docs/open-points.md`)
- SDK output schemas (tools return plain text), structured result envelopes, distinct `isError` for validation errors.
- A silent default `limit` in search and a silent cut of the query to 12 words.
- DNS pinning, a gateway layer, OpenTelemetry, request tracing.
- Live tests against the source sites and a scheduled run of `smoke_test.py`; mutation checks of the guards.
- Re-audit of the changed checks.
