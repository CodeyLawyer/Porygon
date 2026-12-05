# Security policy

## Reporting a vulnerability

Please report security problems **privately** through GitHub:
**Security** tab of this repository, then **Report a vulnerability** (private vulnerability reporting).
Do not open a public issue or pull request for a vulnerability.

Include what is affected, steps to reproduce and, if possible, a suggested fix. This is a
spare-time project: reports are handled on a best-effort basis, without a guaranteed response time.

## Scope

In scope: the server (`server.py`: authentication, rate limiting, request handling), the crawler,
the Docker setup and anything that could expose secrets or indexed content.

Out of scope: the content of third-party websites and documents, and misconfiguration of your own
deployment (for example a weak or leaked `MCP_API_KEY`, or a server reachable without a reverse proxy
while `TRUST_PROXY=true`).

## Please do not

- test against servers you do not operate,
- publish credentials, API keys or indexed third-party content in issues, pull requests or logs.

If you find a credential in this repository or its history, report it privately as above so it can be rotated.
