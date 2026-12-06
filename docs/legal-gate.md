# Release checklist before access for other people

This is a checklist, **not a legal assessment**. The assessment is made by the responsible specialists under
Swiss law. Do not hand out keys to other people before the points below are ticked.

## 1. Sources and rights (legal review)
- [ ] For every enabled source in `SOURCES.md`: terms of use, copyright notice and any ban on automated reading
      or reuse were read and assessed. Sources with reuse restrictions (see `SOURCES.md`, notes) are enabled
      only after that assessment.
- [ ] **VSE member documents** (`EXPOSE_VSE`, `vse.py`): written agreement of the association for access by the
      crawler **and** for making the content available to an AI agent; recorded where the operator keeps it.
      Without it `EXPOSE_VSE` stays off and the source is not crawled.
- [ ] The project name and its use were checked for third-party rights if the service is offered beyond the
      operator.

## 2. Data protection (revDSG)
- [ ] The indexed documents were assessed for personal data. Retention and the process for requests to remove
      single documents (`scripts/hide.py`, `deploy/DEPLOY.md`, "Hide and erase") are defined: who decides, within
      which time, whether hiding is enough or erasure is required. Backups keep texts until rotated.
- [ ] Users are told not to enter customer data or credentials into queries (tool descriptions and landing
      page). The call log has person, tool and key id only, never the arguments.
- [ ] `/status` is public and shows only a state word; alert mails contain only source names and counts.
- [ ] The data register of the host has a line for Porygon (template in `deploy/DEPLOY.md`).

## 3. Answers and instructions
- [ ] Agents are told: no legal advice, cite title, URL and date, mention OCR text, do not invent (server
      `instructions`). The wording was reviewed by the responsible specialist.

## 4. Technology and operations
- [ ] Green CI run on the commit that is deployed.
- [ ] Proxy access log does not contain the `x-api-key` header (probe test in `deploy/DEPLOY.md`).
- [ ] Personal keys issued per person, revocation tested; keys never entered into chats; the old shared
      `MCP_API_KEY` removed once everybody has a personal key.
- [ ] Backup running and a restore tried once; disk size after the first full crawl recorded in `deploy/DEPLOY.md`.
- [ ] `crawler.py --test-mail` delivered; an external monitor watches `/status`.

## Sign-off

| Point | Checked by | Date | Result |
|---|---|---|---|
| Sources and rights (1) | | | |
| Data protection (2) | | | |
| Answers (3) | | | |
| Technology (4) | | | |
