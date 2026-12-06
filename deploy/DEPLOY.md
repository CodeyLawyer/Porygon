# Porygon: deployment and operations

For a Docker host with a shared reverse proxy (see `docker-compose.yml`, `deploy/porygon.caddy`). Hostnames
below are placeholders. Credentials never belong into this repository or into chats: only into the env files
on the server (`chmod 600`).

## Parts

| Part | What |
|---|---|
| `porygon` | MCP server (read-only access to the index), on the proxy network as `porygon:8000` |
| `crawler` | weekly crawler (loop), the only writer; holds the VSE and SMTP settings (`.env.crawler`) |
| volume `porygon-data` | one SQLite index shared by both containers |
| `keys/keys.json` | API key file (hashes only), mounted read-only into the server |
| `deploy/deploy.sh` | deploy with rollback; `deploy/backup.sh`: backup |

Resources: server 256 MB / 0.5 CPU, crawler 768 MB / 0.5 CPU (OCR). Disk budget for the volume: **not measured
yet**. After the first full crawl run `docker system df -v` and `docker compose exec porygon du -sh /data`
and write the figure here: _size after the first full crawl: ______ (date ______)_.

## First installation

```bash
git clone https://github.com/CodeyLawyer/Porygon.git /opt/porygon && cd /opt/porygon
cp .env.example .env && cp .env.crawler.example .env.crawler && chmod 600 .env .env.crawler   # fill in
docker network create edge            # once, if it does not exist
mkdir -p keys && chown 10001:10001 keys && chmod 700 keys
IMAGE_SOURCE=build deploy/deploy.sh   # first time without a CI artifact
```
Then DNS, the proxy site file (`deploy/porygon.caddy`: validate, then **reload, not restart**) and the checks
under "Go-live checks".

## Deploy and rollback

Images are built by CI (artifact `porygon-images`, 7 days). Download and unpack the artifact, copy
`porygon-images.tar.gz` to the host, then:

```bash
cd /opt/porygon
IMAGE_SOURCE=load IMAGE_FILE=~/porygon-images.tar.gz deploy/deploy.sh
```
The script checks the env files, the network and the compose file, **refuses to run while a crawl is running**
(`FORCE=1` aborts it), remembers the running images as `:rollback`, pulls (`--ff-only`), tags the new images with
the Git revision, starts with `--no-build`, waits for "healthy" and **rolls back by itself** if that fails.
Use the CI artifact for the commit you deploy (same revision as the checkout). `IMAGE_SOURCE=build` builds on
the host (fallback). Data is never rolled back.

Manual rollback: `docker tag porygon:rollback porygon:latest && docker tag porygon-crawler:rollback porygon-crawler:latest && docker compose up -d --no-build`.

## API keys

One key per person, only hashes on the server. Run as user 10001 (the image does) so the file is readable by the
server:

```bash
cd /opt/porygon
docker compose run --rm --no-deps -v "$PWD/keys:/keys" porygon python scripts/keys.py create <person>
docker compose run --rm --no-deps -v "$PWD/keys:/keys" porygon python scripts/keys.py revoke <person>
docker compose run --rm --no-deps -v "$PWD/keys:/keys" porygon python scripts/keys.py list
```
The key is printed **once**; hand it over securely, never paste it into a chat, ticket or log (a key that ended up
there counts as compromised: revoke and re-issue). Changes apply without a restart. Moving over from the single
`MCP_API_KEY`: create personal keys, switch the clients (for Copilot Studio: update the connection), then
remove `MCP_API_KEY` from `.env` and restart the server. Back up `keys/keys.json` separately and encrypted.

## Go-live checks

1. `curl -s -o /dev/null -w '%{http_code}\n' https://<host>/health` is 200; `/mcp` without a key is 401.
2. **Log check:** send a request with a probe key (not a real one) and confirm it is **not** in the proxy access
   log: `curl -s -H 'x-api-key: PROBE-NOT-A-REAL-KEY' https://<host>/mcp -o /dev/null`, then
   `grep -c PROBE-NOT-A-REAL-KEY /var/log/caddy/porygon.access.log` must print 0. Residual risk: the proxy's
   error log on 502/504.
3. `docker compose exec -e MCP_URL=http://127.0.0.1:8000/mcp -e MCP_API_KEY=<a key> porygon python smoke_test.py`
   (enter the key yourself, not in a chat).
4. `docker compose exec crawler python crawler.py --test-mail` (needs the SMTP settings) returns 0 and the mail
   arrives.
5. Point an external monitor at `https://<host>/status` and watch the status code only (200 / 503).

## Monitoring and alerts

`GET /status` (no key, no details): `200 ok`, `200 degraded` (single documents defective), `503 stale` (no
successful crawl for `STATUS_STALE_DAYS`, default 9), `503 failed` (a source has an open alert), `503 nodata`
(no index or no run yet). The crawler sends an alert mail for a failed run (at most every 20 h per problem) and
one mail when it works again. Without SMTP settings alerts are only logged. A dead crawler container sends no
mail: only the `/status` probe notices it.

### Runbook

First look: `docker compose logs --tail 200 crawler`, and the source website in a browser.

| Alert text | Meaning | What to do |
|---|---|---|
| `no documents listed` | page layout changed, site blocked or unreachable | open the listing page; if the layout changed, adapt the parser (`server.py` / `sites.py`); the index keeps its last state |
| `listing collapsed to N documents` | fewer than 50 % of the last good run | same; the index was **not** purged. After a legitimate clean-up on the source site, a later run with the new size succeeds only after you accept it: lower `CRAWL_MIN_LISTED_RATIO` for one run |
| `N of M documents could not be fetched` | blocked (403/429), robots.txt now disallows, or many broken links | check the log for HTTP codes; do not retry in a loop, the crawler backs off (24 h, 48 h, then 96 h) |
| `robots.txt of <host> changed` | the site changed its crawling rules | read the new robots.txt in a browser; if still acceptable: `docker compose exec crawler python crawler.py --ack-robots`, otherwise remove the source from `CRAWL_SOURCES` |
| `N defective documents in <source>` | single documents fail in 3 runs in a row (state degraded, weekly mail) | usually a document was removed or moved; no action unless it matters |
| `stale` (only via /status) | no successful crawl for 9 days | check whether the crawler container runs (`docker compose ps`) and the log |

## Schedule and restart

The crawler loop wakes every 20 minutes. A source is crawled when its last successful run is older than 5 days
(`CRAWL_INTERVAL_DAYS` 7 minus 2 days of slack) and the window is open: hour `CRAWL_HOUR` (default 3, container
time = UTC) on `CRAWL_WEEKDAY` (6 = Sunday). The window is decided once per pass, so sources late in the list
still run after a long ElCom crawl. A source that never ran starts immediately. Failed sources are retried at
`CRAWL_HOUR` after 24 h, 48 h, then every 96 h. A restart of the container loses nothing but a running crawl
(documents are committed one by one); the next window crawls again, only changed documents are downloaded.
A lock on the volume (`/data/crawler.lock`) prevents two crawls at the same time. Manual catch-up for single
sources:

```bash
docker compose run -d --no-deps --name porygon-catchup crawler python crawler.py --once --sources baurecht,esti
docker logs --tail 5 porygon-catchup; docker rm porygon-catchup      # when finished
```
(refuses to start while another crawl holds the lock).

## Backup and restore

The index can be rebuilt by a crawl but that takes hours (OCR), so keep a backup:
`deploy/backup.sh` writes a consistent copy with the SQLite backup API (the crawler keeps running) to
`/var/backups/porygon`, checks it and keeps 14 copies. Cron (root): `30 5 * * * cd /opt/porygon && deploy/backup.sh >> /var/log/porygon-backup.log 2>&1`.
Keep a copy off the host as well. **A backup contains all texts, also hidden or erased ones** until it is rotated.

Restore: `docker compose stop crawler porygon`, copy the backup over the file in the volume
(`docker run --rm -v porygon_porygon-data:/d -v /var/backups/porygon:/b alpine cp /b/porygon-<stamp>.db /d/porygon.db`,
then `chown 10001:10001 /d/porygon.db` and remove stale `porygon.db-wal` / `-shm`), `docker compose up -d`.
Try the restore once before you need it.

## Hide and erase

For a request to remove single documents (data protection, copyright). In the crawler container:

```bash
docker compose exec crawler python scripts/hide.py list
docker compose exec crawler python scripts/hide.py hide <id> [--reason TEXT]            # hidden from all answers
docker compose exec crawler python scripts/hide.py hide <id> --purge --yes-really       # erased from the index
docker compose exec crawler python scripts/hide.py hide-source <source>                 # documents stored now
```
Hiding is **not** erasure (text stays in the database and in backups). `--purge` deletes document and full-text
entries, merges the full-text index, vacuums the file and truncates the WAL, and leaves a tombstone so the
crawler does not fetch the document again; older backups keep the text until rotated. Keep the reason generic.

## Inventory line (template for the host's data register)

| porygon | Public documents of Swiss authorities and associations as indexed text (and, if `EXPOSE_VSE` is on, member documents of an association, only in agreement with it); one API key per person stored as hash, the person name, container logs with person, tool and key id (no search texts); `/status` public with a state word only; alert mails with source names and counts | volume `porygon_porygon-data`, `keys/keys.json`, env files, proxy logs, container logs (10 MB x 3) | index refreshed weekly; single documents can be hidden or erased (`scripts/hide.py`); backups 14 days, off-host copy | GitHub (public source repository, CI builds the images) |
