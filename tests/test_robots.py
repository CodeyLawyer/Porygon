from robots import Robots

AGENT = "porygon-elcom-mcp"


def test_no_group_for_us_means_allowed():
    assert Robots("User-agent: googlebot\nDisallow: /", AGENT).allowed("https://x.org/a")


def test_star_group_is_fallback():
    r = Robots("User-agent: *\nDisallow: /private", AGENT)
    assert not r.allowed("https://x.org/private/a.pdf")
    assert r.allowed("https://x.org/public/a.pdf")


def test_specific_group_beats_star():
    txt = "User-agent: *\nDisallow: /\n\nUser-agent: porygon\nDisallow: /secret"
    r = Robots(txt, AGENT)
    assert r.allowed("https://x.org/open")
    assert not r.allowed("https://x.org/secret/x")


def test_longest_match_wins_and_allow_wins_tie():
    r = Robots("User-agent: *\nDisallow: /docs\nAllow: /docs/public", AGENT)
    assert r.allowed("https://x.org/docs/public/a")
    assert not r.allowed("https://x.org/docs/other")
    tie = Robots("User-agent: *\nDisallow: /a\nAllow: /a", AGENT)
    assert tie.allowed("https://x.org/a")


def test_wildcard_and_end_anchor():
    r = Robots("User-agent: *\nDisallow: /*.pdf$\nDisallow: /tmp*/x", AGENT)
    assert not r.allowed("https://x.org/a/b.pdf")
    assert r.allowed("https://x.org/a/b.pdf?download=1")  # $ anchors the end of the URL
    assert not r.allowed("https://x.org/tmp123/x")


def test_empty_disallow_allows_everything():
    assert Robots("User-agent: *\nDisallow:", AGENT).allowed("https://x.org/anything")


def test_consecutive_agents_share_rules_and_comments_are_ignored():
    r = Robots("User-agent: bot1  # comment\nUser-agent: porygon\nDisallow: /x # no", AGENT)
    assert not r.allowed("https://x.org/x/1")


def test_query_string_is_part_of_the_match():
    r = Robots("User-agent: *\nDisallow: /*?session=", AGENT)
    assert not r.allowed("https://x.org/a?session=1")
    assert r.allowed("https://x.org/a?page=1")


def test_percent_encoding_is_compared_decoded():
    r = Robots("User-agent: *\nDisallow: /a b", AGENT)
    assert not r.allowed("https://x.org/a%20b")


def test_deny_everything():
    assert not Robots.deny_everything().allowed("https://x.org/")


def test_pathological_pattern_is_fast():
    import time

    r = Robots("User-agent: *\nDisallow: /" + "*a" * 200 + "$", AGENT)
    t = time.time()
    r.allowed("https://x.org/" + "a" * 5000)
    assert time.time() - t < 2
