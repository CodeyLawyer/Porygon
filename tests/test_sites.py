"""Page selection from the sitemaps (sites.py)."""

import server
import sites

BT = "https://pronovo.ch/de/herkunftsnachweise/erneuerbare-treib-und-brennstoffe-bt/"


def test_only_the_broken_pronovo_page_is_left_out():
    urls = [BT, BT + "betriebsdokumente/", BT + "dokumente-branchenanlaesse/", BT + "import-gas-hkn/"]
    xml = "".join(f"<loc>{u}</loc>" for u in urls)
    assert sites.select_pages(sites.SITES["pronovo"], xml) == [urls[0], urls[1], urls[3]]


def test_every_site_is_registered_everywhere():
    for key, site in sites.SITES.items():
        assert site.key == key and site.host in sites.EXTRA_HOSTS
        assert key in server.SOURCE_LABEL and key in server.SOURCE_INFO and server._search_sources(key) == [key]
        assert f'"{key}"' in server.search_documents.__doc__


def test_pdf_filter_drops_superseded_foreign_and_off_topic_files():
    base = "https://www.metas.admin.ch/dam/de/sd-web/x/"
    metas = sites.SITES["metas"]
    assert sites.wants_pdf(metas, "Weisungen EMmV", base + "20261001_Weisungen_EMmV_de.pdf")
    assert not sites.wants_pdf(metas, "Weisungen EMmV", base + "20181105_weisungen_emmv-d.pdf")
    kbob = sites.SITES["kbob"]
    assert sites.wants_pdf(kbob, "KBOB-Empfehlung UKV", "https://www.kbob.admin.ch/a_UKV_Publikation_DE.pdf")
    assert not sites.wants_pdf(kbob, "Generic cabling", "https://www.kbob.admin.ch/a_UKV_Publikation_EN.pdf")
    assert sites.wants_pdf(sites.SITES["bacs"], "anything", "https://www.bacs.admin.ch/x_en.pdf"), "no filter, no change"
