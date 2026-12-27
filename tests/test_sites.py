"""Page selection from the sitemaps (sites.py)."""

import sites

BT = "https://pronovo.ch/de/herkunftsnachweise/erneuerbare-treib-und-brennstoffe-bt/"


def test_only_the_broken_pronovo_page_is_left_out():
    urls = [BT, BT + "betriebsdokumente/", BT + "dokumente-branchenanlaesse/", BT + "import-gas-hkn/"]
    xml = "".join(f"<loc>{u}</loc>" for u in urls)
    assert sites.select_pages(sites.SITES["pronovo"], xml) == [urls[0], urls[1], urls[3]]
