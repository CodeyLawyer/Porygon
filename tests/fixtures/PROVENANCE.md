# Recorded pages (fixtures)

Real pages of the source websites, recorded on 07.12.2026 with a plain GET (User-Agent of the crawler) and stored
gzipped, unchanged. They are the input of `tests/test_parsers.py`: the parsers are tested against what the sites
really served, not against hand-written HTML. Public pages of the named authorities; used here only to test the
parsers.

To refresh a fixture (the tests then show whether the parser still copes with the current layout): fetch the URL again,
gzip it to the same name, update the row below, and adjust the minimum counts in the test if the content legitimately
changed. If a refreshed page breaks a test, the site layout changed and the parser needs work (see SOURCES.md).

| File | URL | Bytes (uncompressed) | SHA-256 (first 16) |
|---|---|---|---|
| `elcom_weisungen.html.gz` | https://www.elcom.admin.ch/de/weisungen | 204692 | `a1074eca4caba33a` |
| `elcom_medien.html.gz` | https://www.elcom.admin.ch/de/medienmitteilungen | 172266 | `6bb885e0aa9005f5` |
| `esti_weisungen.html.gz` | https://www.esti.admin.ch/de/dokumentation/esti-weisungen/esti-weisungen | 98177 | `093e8cb410a0aa27` |
| `bfe_smartgrids.html.gz` | https://pubdb.bfe.admin.ch/de/sammlungen/smartgrids-index.html | 44789 | `0cb39f498a45202e` |
| `swissgrid_as.html.gz` | https://www.swissgrid.ch/de/home/customers/topics/ancillary-services/as-documents.html | 111328 | `52cf61956da072bf` |
| `zug_index.html.gz` | https://www.zg.ch/behoerden/baudirektion/direktionssekretariat/planungs-und-baugesetz-fragen-und-antworten-zur-anwendung/index-tab | 95014 | `831daff534b49fa3` |
| `luzern_pbg.html.gz` | https://baurecht.lu.ch/Erlaeuterungen_PBG | 128418 | `c8f1e8982938a924` |
| `nw.html.gz` | https://www.nw.ch/anwendungbaurecht | 160608 | `01fe7b4e5fb3430d` |
