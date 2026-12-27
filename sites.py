"""Web sites indexed by the weekly crawler (pages found through their sitemap, plus PDF lists).

Each Site selects its pages from the sitemap with include/exclude patterns on the URL path.
These sources are searched with search_documents / get_indexed_document (no live list tools).
Approved sources and their usage notes: see SOURCES.md.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import unquote, urljoin, urlparse


@dataclass(frozen=True)
class Site:
    key: str  # source name in the index
    label: str  # shown in results
    host: str
    sitemaps: tuple[str, ...] = ()
    include: str = ""  # regex on the URL path; empty = everything
    exclude: str = ""
    pdfs: bool = False  # also index PDFs linked from the selected pages (same allowlisted hosts)
    pdf_exclude: str = ""  # regex on "<link title> <url>" of a linked PDF; matches are not indexed
    pdf_pages: tuple[tuple[str, str], ...] = ()  # (category, page url) lists of PDFs, no sitemap
    max_pages: int = 400


SITES: dict[str, Site] = {
    "pronovo": Site(
        key="pronovo", label="Pronovo", host="pronovo.ch",
        sitemaps=("https://pronovo.ch/page-sitemap1.xml", "https://pronovo.ch/page-sitemap2.xml"),
        include=r"^/de/",  # documents under /downloads are disallowed by robots.txt: pages only
        # Listed in the sitemap, but the site itself answers HTTP 500 (WordPress error) since at least 09.12.2026.
        # Remove this line once the page works again.
        exclude=r"/erneuerbare-treib-und-brennstoffe-bt/dokumente-branchenanlaesse/?$",
    ),
    "edoeb": Site(
        key="edoeb", label="EDÖB", host="www.edoeb.admin.ch",
        sitemaps=("https://www.edoeb.admin.ch/sitemap/de.xml",),
        include=r"merkblatt|leitfaden|faq|7-fragen|datenschutz|cookie|data-breach|checkliste|"
                r"forschung|vereine|arbeitgeber|ki-und|hilfsmittel|bearbeitung|privatwirtschaft|"
                r"bundesorgane|auskunft|rechtsgrundlagen",
        exclude=r"medienmitteilung|arbeiten-beim|stellen|kontakt|overview|impressum|untersuchung-gegen|"
                r"gaestelisten|taetigkeitsbericht|datenschutztag|besuch|treffen|covid|coronavirus|"
                r"zollpolizei|schuetzenvereine|add-conti|wirtschaftsauskunftei|schengen|"
                r"/\d{6,8}-(?!.*(merkblatt|leitfaden|erlaeuterungen))",
        pdfs=True,
    ),
    "bacs": Site(
        key="bacs", label="BACS", host="www.bacs.admin.ch",
        sitemaps=("https://www.bacs.admin.ch/sitemap/de.xml",),
        include=r"meldepflicht|ransomware|schwachstellen-management|ikt-minimalstandard|"
                r"informationssicherheit-des-bundes|cyberangriff-wie|empfehlungen-fuer|e-mail-vorlage|"
                r"lageberichte|melden-einer|kmu|checkliste|leitfaden|merkblatt|isg|kritische",
        exclude=r"halbjahresbericht|phishing|warnung|update-der|statistik-schwachstellen|ruag|xplain|"
                r"kryptowallet|paypal|vignette|ahv|anlass|schwachstelle-in|zero-day|verwundbarkeit|"
                r"sicherheitsupdate|trojaner|telefonanrufe|vorsicht|delegierter|awareness|explorer|drucker|"
                r"sigred|pulse-secure|betruegerisch|patches|-event-",
        pdfs=True,
    ),
    "bakom": Site(
        key="bakom", label="BAKOM", host="www.bakom.admin.ch",
        sitemaps=("https://www.bakom.admin.ch/sitemap/de.xml",),
        include=r"fernmelde|telekom|fmg|fdv|rufnummer|nummerier|mobilfunk|breitband|glasfaser|netzneutral|"
                r"roaming|interkonnektion|universaldienst|notruf|kundenschutz|schlichtung|ombudscom|"
                r"internet|domain|anbieter|preise-fuer|faq|fragen-und-antworten|marktbeobachtung|"
                r"konzessionierung|zugang|infrastruktur",
        exclude=r"radio|fernseh|tv-|srg|dab|presse|film|programm|medien|billag|serafe|abgabe|gebuehr|"
                r"funkanlagen|amateurfunk|seefunk|schiff|kurs|ukw|sb25|tpdata|sprache|frequenz|telex|x121|governance",
    ),
}

SITES["energieschweiz"] = Site(
    key="energieschweiz", label="EnergieSchweiz", host="www.energieschweiz.ch",
    sitemaps=("https://www.energieschweiz.ch/sitemap-0.xml",),
    include=r"^/(ladeinfrastruktur|gemeinden|unternehmen|erneuerbare-energien|tools)(/|$)",
    exclude=r"roadmap-elektromobilitaet|/stories|podcasts|fahr-mit-dem-strom|geschaeftsbericht|"
            r"veranstaltungen|agenda",
)

ENDK_PUBLIKATIONEN = "https://endk.ch/publikationen/"
ENDK_MUKEN = "https://energiehub-gebaeude.ch/energiepolitik-der-kantone/muken-2025/"
SITES["endk"] = Site(
    key="endk", label="EnDK", host="endk.ch",
    pdf_pages=(
        ("Publikationen und Stellungnahmen", ENDK_PUBLIKATIONEN),
        ("MuKEn 2025", ENDK_MUKEN),
    ),
)

# Further federal sites. Their PDF lists are broad, so pdf_exclude drops what does not belong here: other languages,
# law texts (covered elsewhere), superseded versions and topics without a link to energy, water, telecom or procurement.
_OTHER_LANGUAGE = (r"(?:[-_ ]|%20)(?:en|fr|it|e|f|i)\.pdf|\bcomun[ei]\b|\bmunicipio\b|\bcommune\b|\bville de\b|"
                   r"r[èe]glement amiable|recomman?dation|raccomandazione|r[ée]vision d'|declaration of|"
                   r"general terms|autodichiarazione|KBOB.recommendation")

SITES["preisueberwacher"] = Site(
    key="preisueberwacher", label="Preisüberwacher", host="www.preisueberwacher.admin.ch",
    sitemaps=("https://www.preisueberwacher.admin.ch/sitemap/de.xml",),
    include=r"^/de/(elektrizitaet|energie|fernwaerme(tarife|-gemeinde|-kantone)?|gas(tarife|-gemeinde)?|"
            r"wasser(-kantone)?|infrastruktur|telekommunikation|informationen-(unternehmen|"
            r"fuer-(gas|wasser)versorger|fuer-gemeinden-kantone-bund)|"
            r"faq-(energie|telko|wabab|oeff-hand|relative-marktmacht)|"
            r"haeufige-fragen-(von-privaten|zur-konsultationspflicht)[a-z0-9-]*|"
            r"kommentierung-des-preisueberwachungsgesetzes|grundlagenpapiere|"
            r"preisvergleiche-des-preisueberwachers|prinzipien-der-preisueberwachung|"
            r"welche-preise-koennen[a-z-]*|sie-vertreten-eine-gemeinde|"
            r"studien-(und-)?analysen-20(1[6-9]|2\d))$",
    pdfs=True,
    pdf_exclude=_OTHER_LANGUAGE + r"|jahresbericht|jahrespressekonferenz|spital|spitex|pflegeheim|arzt|medikament|"
                r"generika|tarmed|zahn|labor|notar|kaminfeger|parkier|\bpost\b|\bsbb\b|swisspass|booking|abfall-energie",
)
SITES["metas"] = Site(
    key="metas", label="METAS", host="www.metas.admin.ch",
    sitemaps=("https://www.metas.admin.ch/sitemap/de.xml",),
    include=r"^/de/(energie-und-mobilitaet|elektromobilitaet|haeufige-fragen-elektromobilitaet|"
            r"regulierung-ladestationen-elektrofahrzeuge|legalevcharge-de|elektrizitaet|elektrische-energie|"
            r"gesetzliche-metrologie|gesetzlich-geregelte-messmittel|messmittelspezifische-verordnungen-ejpd|"
            r"metrologierecht-verstehen|rechtliche-grundlagen|inverkehrbringen-von-messmitteln|"
            r"(pruefung|kontrolle|konformitaetsbewertungen)-von-messmitteln|"
            r"nationale-zulassung-messmittel-schweiz|eichung|eichaemter-und-eichstellen-schweiz|"
            r"konsultation-revision-emmv|ueberblick-ueber-aenderungen-der-weisungen-zur-(emmv|tmmv)|"
            r"aenderungen-weisungen-ueber-sicherung-von-messmitteln)$",
    pdfs=True,
    # weisungen-emmv from 2015 to 2019 are superseded versions; the current one stays
    pdf_exclude=r"/201\d{5}[-_]weisungen[-_]emmv|verteilerliste|alkohol|schankgef|raummass|laengenmess|längenmess|lmmv|"
                r"vflaw|nswv|nichtselbst|mengenangab|taxameter|abgas|schall|geschwindigkeit|zulassungen_19",
)
SITES["bkb"] = Site(
    key="bkb", label="BKB", host="www.bkb.admin.ch",
    sitemaps=("https://www.bkb.admin.ch/sitemap/de.xml",),
    include=r"^/de/(agb-des-bundes|anbieterfreundlichekeit[a-z-]*|arbeitsschutzbestimmungen[a-z-]*|"
            r"bekanntgabe-der-beschaffungen[a-z0-9-]*|beschaffungsleitfaden-trias|beschaffungsstrategie|hilfsmittel|"
            r"korruptionspraevention|mustervertragsklausel[a-z-]*|nachhaltige-oeffentliche-beschaffung|"
            r"preisniveaurechner|recht-und-support|rechtliche-grundlagen|revision-des-oeffentlichen[a-z-]*|"
            r"sanktionen|selbstdeklaration[a-z-]*|simapch[a-z-]*|themen-instrumente|totalrevision[a-z-]*|"
            r"ueber-die-woeb|unbefangenheitserklaerung)$",
    pdfs=True,
    pdf_exclude=_OTHER_LANGUAGE + r"|federal act|ordinance|agreement on|model contract|archiv|stenfo",
)
SITES["kbob"] = Site(
    key="kbob", label="KBOB", host="www.kbob.admin.ch",
    sitemaps=("https://www.kbob.admin.ch/sitemap/de.xml",),
    include=r"^/de/(benuetzungshinweise[a-z-]*|beschaffungs-und-vertragswesen|kbob-leitfaeden[a-z-]*|"
            r"mustervertraege-und-publikationen|neue-bestimmungen-im-werkvertragsrecht[a-z0-9-]*|preisaenderungen|"
            r"umsetzung-des-beschaffungsrechts|weisungen-zuhanden[a-z-]*|bauwerksdokumentation[a-z-]*|"
            r"gebaeudetechnik[a-z-]*|digitalisierung-und-bim)$",
    pdfs=True,
    pdf_exclude=_OTHER_LANGUAGE + r"|working_with_bim",
)
SITES["bafu"] = Site(
    key="bafu", label="BAFU", host="www.bafu.admin.ch",
    sitemaps=("https://www.bafu.admin.ch/sitemap/de.xml",),
    include=r"^/de/((hochspannungsleitungen|mobilfunk|kabelleitungen|transformatorenstationen|photovoltaikanlagen|"
            r"richtfunk)[a-z0-9-]*|qualitaetssicherung-zur-einhaltung[a-z-]*|"
            r"elektrosmog-(grenzwerte|vollzug|rechtsetzung|erlaeuternde|liste)[a-z-]*|"
            r"vollzugshilfen-(elektrosmog|boden|laerm|uvp|recht|altlasten)|bodenschutz-beim-bauen|grundwasserschutz|"
            r"(ermittlung-)?(baulaerm|industrielaerm)|branchenloesung-fuer-sf6|kaeltemittel|"
            r"fachbewilligung-fuer-den-umgang-mit-kaeltemitteln|was-ist-die-uvp|die-uvp-kurz-erklaert|"
            r"wer-prueft-die-umweltvertraeglichkeit|wie-laeuft-eine-uvp-ab|"
            r"(faq|finanzierung)-sanierung-wasserkraft|okologische-sanierung-der-wasserkraft|"
            r"sanierungen-mit-oder-ohne-bauvorhaben[a-z-]*|vollzugshilfe-uwg)$",
    pdfs=True,
    pdf_exclude=_OTHER_LANGUAGE + r"|zertifikat|bescheinigung|flugl|flugplatz|seilbahn|sportl|eisenbahn|"
                r"nationalstrass|strassenl|sonroad|schienen|abgestellten|teilchenbeschl|pflanzenschutz|rundfunk|"
                r"motorfahrzeug|lebensmittel|verkehrsintensiv|biphenyl|schiess",
)
SITES["comcom"] = Site(
    key="comcom", label="ComCom", host="www.comcom.admin.ch",
    sitemaps=("https://www.comcom.admin.ch/sitemap/de.xml",),
    include=r"^/de/(glasfaser[a-z-]*|fiber-to-the-home-ftth|fibre-to-the-home[a-z-]*|das-glasfasernetz[a-z0-9-]*|"
            r"zugang-bep|virtual-unbundling[a-z-]*|entbuendelung|bitstromzugang|interkonnektion|interconnect-peering|"
            r"kabelkanalisationen|kollokation|mietleitungen|mobilterminierung|network-sharing|nummernportabilitaet|"
            r"grundversorgung|haeufige-fragen|konzessionen|preise|festnetz[a-z-]*|breitband[a-z-]*|"
            r"marktanteile[a-z-]*|mobilfunk[a-z]*|modern-equivalent[a-z-]*|verzinsung[a-z-]*|verrechnen[a-z-]*|"
            r"rechtswege|zustaendigkeiten|auftrag-der-kommission|entscheide|entscheide-20(1[6-9]|2\d)-\d+|"
            r"stellungnahmen-der-comcom|berichte-der-comcom|taetigkeitsbericht|vergabe-der-ab-2029[a-z-]*|"
            r"5g-und-strahlung|messungen-immissionen-nis|gesuchsformular)$",
    pdfs=True,
    pdf_exclude=r"barrierefrei|01-nummern|imt-2000|umts",
)
SITES["weko"] = Site(
    key="weko", label="WEKO", host="www.weko.admin.ch",
    sitemaps=("https://www.weko.admin.ch/sitemap/de.xml",),
    include=r"^/de/(bekanntmachungen-erlaeuterungen|merkblaetter|"
            r"hinweise-zu-(submissionsabreden|unzulaessigen-verhaltensweisen)|"
            r"kartellrechtliche-empfehlungen-und-hinweise|relative-marktmacht|beschaffungen|beschaffungsmaerkte|"
            r"binnenmarkt(-|gesetz-)uebersicht|praxis-binnenmarktgesetz|konzessionen|marktzugang|marktzugangsrechte|"
            r"meldeformulare|meldung|selbstanzeige[a-z-]*|faq|praesentationen-stellungnahmen|geschaeftskunden|"
            r"anzeigen)$",
    pdfs=True,
    pdf_exclude=_OTHER_LANGUAGE + r"|botschaft|interkantonale vereinbarung|nicht aktuell|kfz|wechselkurs|programm vom",
)

EXTRA_HOSTS = {"pronovo.ch", "www.edoeb.admin.ch", "www.bacs.admin.ch", "www.bakom.admin.ch",
               "endk.ch", "energiehub-gebaeude.ch", "www.energieschweiz.ch",
               "www.preisueberwacher.admin.ch", "www.metas.admin.ch", "www.bkb.admin.ch", "www.kbob.admin.ch",
               "www.bafu.admin.ch", "www.comcom.admin.ch", "www.weko.admin.ch"}

_LOC_RE = re.compile(r"<loc>([^<]+)</loc>")
_LINK_RE = re.compile(r'<a\b[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_PDF_RE = re.compile(r"\.pdf(?:$|[?#])", re.I)


def doc_id(key: str, url: str) -> str:
    p = urlparse(url)
    return f"{key}:" + hashlib.sha1((p.hostname + p.path).encode()).hexdigest()[:10]


def select_pages(site: Site, sitemap_xml: str) -> list[str]:
    inc = re.compile(site.include, re.I) if site.include else None
    exc = re.compile(site.exclude, re.I) if site.exclude else None
    out = []
    for url in _LOC_RE.findall(sitemap_xml):
        url = unescape(url)
        if url.endswith(".xml") or urlparse(url).hostname != site.host:
            continue
        path = urlparse(url).path
        if inc and not inc.search(path):
            continue
        if exc and exc.search(path):
            continue
        out.append(url)
    return out


def wants_pdf(site: Site, title: str, url: str) -> bool:
    """False for a linked PDF that the site definition leaves out (other language, superseded, off topic)."""
    return not (site.pdf_exclude and re.search(site.pdf_exclude, f"{title} {url}", re.I))


def sitemap_children(xml: str) -> list[str]:
    return [u for u in (unescape(x) for x in _LOC_RE.findall(xml)) if u.endswith(".xml")]


def page_title(html: str) -> str:
    for pat in (r"<h1[^>]*>(.*?)</h1>", r"<title>(.*?)</title>"):
        m = re.search(pat, html, re.S | re.I)
        if m:
            t = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip()
            if t:
                return t
    return ""


def title_from_filename(url: str) -> str:
    name = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    name = re.sub(r"\.pdf$", "", name, flags=re.I)
    name = re.sub(r"^\d{6,8}[_-]", "", name)
    return re.sub(r"\s+", " ", re.sub(r"[_-]+", " ", name)).strip()


def pdf_links(html: str, page_url: str) -> list[tuple[str, str]]:
    """(title, absolute url) for every PDF link on a page; title from the link text or file name."""
    seen, out = set(), []
    for href, label in _LINK_RE.findall(html):
        href = unescape(href)
        if not _PDF_RE.search(href):
            continue
        url = urljoin(page_url, href)
        if url in seen:
            continue
        seen.add(url)
        text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", label))).strip()
        out.append((text or title_from_filename(url), url))
    return out
