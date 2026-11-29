import pytest

from lead_router.domains import normalize_domain, website_mismatch


@pytest.mark.parametrize("raw,expected", [
    ("https://www.Figma.com/", "figma.com"),
    ("notion.so", "notion.so"),
    ("  HTTP://WWW.Gusto.com  ", "gusto.com"),
    ("https://zapier.com/", "zapier.com"),
    ("hubspot.com", "hubspot.com"),
    ("https://figma.bot/SkillsinCommunity", "figma.bot"),
    ("https://example.com:8080/a?b=1#c", "example.com"),
    ("example.com.", "example.com"),
    ("", None),
    ("   ", None),
    (None, None),
])
def test_normalize(raw, expected):
    assert normalize_domain(raw) == expected


def test_mismatch_figma_bot_vs_figma_com():
    note = website_mismatch("figma.com", "https://figma.bot/SkillsinCommunity")
    assert note == "Clay website figma.bot doesn't match figma.com"


def test_mismatch_notion_com_vs_notion_so():
    assert "notion.com" in website_mismatch("notion.so", "https://notion.com")


@pytest.mark.parametrize("domain,site", [
    ("gusto.com", "http://www.gusto.com"),
    ("zapier.com", "https://zapier.com/"),
    ("hubspot.com", "hubspot.com"),
])
def test_no_mismatch_when_formatting_differs_only(domain, site):
    assert website_mismatch(domain, site) is None


def test_missing_website_is_flagged():
    assert website_mismatch("x.com", "") is not None
