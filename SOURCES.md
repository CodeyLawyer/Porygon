# Porygon: data sources

Single list of all sources. **Only sources under "Included" are served by the server.**
A source is added only after explicit approval by the project owner; proposals are not built.
Last updated: 27.12.2026

## Included (live in the server)

| Source | Content | Access | Refresh | Since |
|---|---|---|---|---|
| ElCom: Weisungen | directives (PDF) | public web page | live, listing cache 1 h | 08.11.2026 |
| ElCom: Mitteilungen | communications (PDF) | public web page | live, 1 h | 08.11.2026 |
| ElCom: Berichte und Studien | reports, studies, weekly Marktberichte | public web pages | live, 1 h | 08.11.2026 |
| ElCom: Stellungnahmen, Newsletter, Informationsveranstaltungen | PDFs | public web pages | live, 1 h | 08.11.2026 |
| ElCom: Häufige Fragen | HTML Q&A | public web pages | live, 1 h | 08.11.2026 |
| ElCom: Verfügungen | 514 decisions (PDF; 79 have no file extension, detected by content) | public, robots allows | live, 1 h | 15.11.2026 |
| ElCom: Medienmitteilungen | press releases (HTML); the site lists only the newest 7, the weekly crawler accumulates an archive | public | live (newest) + weekly archive | 15.11.2026 |
| ESTI: Weisungen, Mitteilungen | 31 technical directives + 153 notices 2004-2026 (PDF) | `Allow: /`; federal legal notice could not be read (HTTP 403) | live, 1 h | 15.11.2026 |
| BFE: Herkunftsnachweis-FAQ, publications | 49 FAQ entries (HTML) + 26 PDFs from two pubdb collections (Smart Grids, Anschlussbedingungen für Produzenten) | robots allows; federal legal notice not readable | live, 1 h | 15.11.2026 |
| Swissgrid: ancillary services, tariffs, grid connection | 17 PDFs | robots `Allow: /`; **legal notice: copyright reserved, reproduction/use for public or commercial purposes needs written consent** | live, 1 h | 15.11.2026 |
| Pronovo (`pronovo.ch/de/`) | 65 web pages (one more is left out because the site answers it with HTTP 500, see `sites.py`): Herkunftsnachweise, Förderung (Einmalvergütung, MKF), FAQ, Auktionen. Documents under `/downloads` are **not** fetched (robots.txt disallows them) | robots: `Disallow: /downloads`, `/img`; AI crawlers not blocked | weekly crawl (search only) | 15.11.2026 |
| EDÖB (Datenschutz) | 45 selected pages (Merkblätter, Leitfäden, FAQ, Datenschutz-Folgenabschätzung, KI und Datenschutz, Arbeitgeber, Forschung, Vereine) plus the PDFs they link | selection by URL pattern in `sites.py`; robots allows; federal legal notice not readable | weekly crawl (search only) | 15.11.2026 |
| BACS (Cybersicherheit) | 21 selected pages (Meldepflicht incl. FAQ and legal basis, Ransomware, Schwachstellen-Management, IKT-Minimalstandards, KMU, Lageberichte) plus linked PDFs; no warnings/news/half-year reports | selection by URL pattern; robots allows | weekly crawl (search only) | 15.11.2026 |
| BAKOM (Telekom) | ~120 selected pages on telecom regulation (Breitband, Glasfaser, Fernmeldedienste, Netzneutralität, Preise, Notruf, Domain, Roaming); radio/TV, frequencies, amateur radio excluded. **Selection by keywords in the URL; some noise and gaps possible** | robots allows | weekly crawl (search only) | 15.11.2026 |
| EnDK (Energiedirektorenkonferenz) | ~87 PDFs: Stellungnahmen and Publikationen (`endk.ch/publikationen/`) + MuKEn 2025 documents (`energiehub-gebaeude.ch`) | robots allows (both hosts) | weekly crawl (search only) | 15.11.2026 |
| EnergieSchweiz (`energieschweiz.ch`) | 220 practice pages: Ladeinfrastruktur, Gemeinden, Unternehmen, Erneuerbare Energien, Tools; without e-mobility roadmap, stories, podcasts, consumer pages. Mixed depth, partly marketing | robots only blocks `/search` | weekly crawl (search only) | 30.11.2026 |
| Preisüberwacher | ~40 pages (gas, district heating, water, electricity, telecom, FAQ, consultation duty, studies since 2016) + ~240 linked PDFs: newsletters, studies, settlements, recommendations. Includes ~50 water tariff documents on single municipalities and utilities, and two decisions in the ACTV case (Bundesgericht 2004, Rekurskommission für Wettbewerbsfragen 2001) that the authority publishes itself; kept by decision of the project owner 27.12.2026. Without health, post, transport, annual reports (filter by keywords, some noise possible) | robots allows; federal legal notice: reproduction needs written consent (see usage notes) | weekly crawl (search only) | 27.12.2026 |
| METAS (metrology) | 23 pages (electricity and heat meters, EV charging stations, verification, legal metrology) + ~20 PDFs; superseded EMmV directives and unrelated instruments left out | robots allows; federal legal notice: reproduction needs written consent (see usage notes) | weekly crawl (search only) | 27.12.2026 |
| BKB (federal procurement conference) | 22 pages + ~55 PDFs: guides, recommendations, GTC of the Confederation, sanctions. **Written for the Confederation (BöB/VöB); cantonal and municipal bodies are under the IVöB** | robots allows; federal legal notice: reproduction needs written consent (see usage notes) | weekly crawl (search only) | 27.12.2026 |
| KBOB (construction procurement) | 11 pages + ~100 PDFs: guides, model contracts, price adjustment, building technology. Same note as BKB | robots allows; federal legal notice: reproduction needs written consent (see usage notes) | weekly crawl (search only) | 27.12.2026 |
| BAFU: enforcement aids | 42 pages + ~130 PDFs: NISV (power lines, transformer stations, mobile antennas), construction and industrial noise, soil, contaminated sites, EIA, SF6, refrigerants, hydropower remediation | robots allows; federal legal notice: reproduction needs written consent (see usage notes) | weekly crawl (search only) | 27.12.2026 |
| ComCom | 51 pages + ~80 PDFs: network access, interconnection, fibre, licences, decisions of the commission (partly French), statements | robots allows; own legal notice: reproduction needs written consent | weekly crawl (search only) | 27.12.2026 |
| WEKO | 21 pages + ~35 PDFs: notices, explanations, leaflets, bid rigging, notification forms, internal market. No court decisions, no annual reports | robots allows; federal legal notice: reproduction needs written consent (see usage notes) | weekly crawl (search only) | 27.12.2026 |
| VSE (strom.ch): documents (`/de/download`, partly member-only) | PDFs (scans recognised by OCR); zip/xlsx skipped | login with an own member account (`.env.crawler`). **Only permitted in agreement with the VSE; without that agreement this source must not be used.** Served by the MCP tools only with `EXPOSE_VSE=true` | weekly crawl (search only) | optional |
| Full-text index (ElCom without Marktberichte, all building-law commentaries) | text of the documents above in SQLite | same sources, crawled politely | weekly | 15.11.2026 |
| Kanton Zug: Kommentar PBG und V PBG | 202 web pages (one per paragraph) | robots.txt only blocks `/.magnolia` | live, 1 h | 15.11.2026 |
| Kanton Luzern: baurecht.lu.ch | 245 PDFs (Erläuterungen PBG, Anwendungshilfen, ...) | robots allows; **site disclaimer forbids public/commercial reuse without written consent** | live, 1 h | 15.11.2026 |
| Kanton Nidwalden: Praxishilfe PBG | 1 PDF (Version 5, ~450'000 characters) | no robots.txt; no usage text found | live, 1 h | 15.11.2026 |
| Kanton St. Gallen: Handbuch PBG, Kreisschreiben | 7 PDFs; the handbook is a real article-by-article commentary (state 10.10.2023); one PDF is the superseded old version | `/content/` blocked but `/content/dam/` allowed; PDFs are served under `/recht/` (not blocked) | live, 1 h | 15.11.2026 |
| Kanton Thurgau: Erläuterungen zum PBG | 10 PDFs (chapters 1-9, change history) | `/route/` blocked for all; **since December 2026 the robots.txt names and blocks AI crawlers** (GPTBot, ClaudeBot and others). Kept by decision of the project owner 27.12.2026, exception to the rule below; no written consent on file | live, 1 h | 15.11.2026 |
| Kanton Aargau: Erläuterungen Bau- und Nutzungsrecht (BNR) | 3 PDFs (BNR 3.1 is from 2014, corrections 2019, IVHB 2026) | path not blocked; official source (replaces the law-firm site) | live, 1 h | 15.11.2026 |
| Kanton Graubünden: Arbeitshilfe KRG, Wegleitungen Nutzungsplanung | 39 PDFs; **Arbeitshilfe KRG is from 2010 and partly outdated**; some are presentations or leaflets | path not blocked; **site notice requires written consent for reuse for public/commercial purposes** | live, 1 h | 15.11.2026 |
| Kanton Obwalden: Praxishandbuch Bauen ausserhalb der Bauzone | 1 PDF (state 01.01.2025); covers only building outside the building zone | robots.txt empty | live, 1 h | 15.11.2026 |

Usage notes: sources marked above as requiring written consent (Luzern, Graubünden, Swissgrid) forbid reuse for public or commercial purposes without consent; use the index internally only and check the terms of every source before wider use. 
Federal sites (admin.ch), read on 27.12.2026: the general legal notice (<https://www.admin.ch/de/rechtliches>) reserves copyright and asks for prior written consent for the reproduction of any element. Whether that covers an internal index, and how far official documents are protected at all, was **not** assessed; see `docs/legal-gate.md`.

## Proposed (waiting for approval, not built)

| Source | Content | Open points |
|---|---|---|
| ZH, Baudirektion | [Harmonisierung Baubegriffe](https://www.zh.ch/de/planen-bauen/baubewilligung/infos-baubehoerden-fachstellen/harmonisierung-baubegriffe.html): Leitfaden, FAQ, synopses (2017/2019) | no PBG commentary; low relevance |
| Baar ZG (municipality) | Bauordnung with integrated Wegleitung (69 pages, oereblex.zg.ch) | state 01.03.2016, outdated; current version not checked |
| Stadt Bern | Erläuterungsbericht zu Bauordnungsänderungen (2018) | planning report, probably not relevant |
| Kanton Bern | cantonal Praxishilfen | the standard commentary (Zaugg/Ludwig) is a paid book, **not** included |
| ElCom Medienmitteilungen: full archive | older press releases | the site loads them via a JavaScript call (no static URL found); until then the archive grows weekly |
| BFE: further web pages and pubdb collections | explanatory pages (mostly link to law texts) | low added value; other pubdb collections not relevant (e.g. dams) |

Not opened, only seen in search results: ZH municipalities Bubikon, Stallikon, Hombrechtikon.

## Excluded

| Source | Reason |
|---|---|
| Law texts (Fedlex, cantonal law collections such as bgs.zg.ch) | decision of the project owner 15.11.2026: already covered by another MCP server (opencaselaw) |
| Court decisions (Bundesgericht, Bundesverwaltungsgericht) | decision of the project owner 15.11.2026: covered by opencaselaw. Exception: two decisions in the ACTV case among the Preisüberwacher PDFs (see above) |
| SZ (sz.ch), GL (gl.ch), Küsnacht ZH (kuesnacht.ch), AI (ai.ch) | robots.txt blocks AI crawlers; only with written consent of the authority. SZ and GL have no PBG commentary anyway; Küsnacht's Wegleitung zur BZO (64 pages) would be the best municipal example |
| baugesetz.chkp.ch (Aargau) | private law-firm site, not an authority; superseded by the official AG source |

## Checked, nothing found (no cantonal commentary or Praxishilfe on the building law)

Uri, Appenzell AR, Appenzell AI, Schaffhausen, Solothurn, Basel-Landschaft, Basel-Stadt, Freiburg,
Wallis; Tessin not checked. No municipal commentary found for Stadt Zürich, Luzern, Zug,
Winterthur, St. Gallen, Basel, municipalities in Schwyz and Luzern; Aargau municipalities only
refer to the cantonal BNR. Based on search results and partial site review; a hit is not excluded.

## Rules

- Public, official sources only (VSE excepted, see approval above); respect robots.txt and terms of use.
- Hosts whose robots.txt blocks AI crawlers are not included without written consent. Exception: Kanton Thurgau (decision of the project owner, 27.12.2026).
- Praxishilfen and commentaries are not legally binding; answers must link to the original page.
- No credentials in code, image or repository.
