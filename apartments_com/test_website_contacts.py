"""Offline tests for the website contacts option (website_contacts_crawl_mode)
of listings/details: the listing's own website read for emails, phones and
socials. The option belongs to the hosted service (contact_client.py and the
contact scraper); where that module is absent, this file is skipped.

    python -m pytest apartments_com/test_website_contacts.py -q
"""
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

cc = pytest.importorskip("contact_client", reason="website contacts are an option of the hosted service")

import cache  # noqa: E402
import config  # noqa: E402
from apartments_com import api, schemas  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def load(name):
    path = os.path.join(FIXTURES, name)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    with gzip.open(path + ".gz", "rt", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(autouse=True)
def _no_response_cache(monkeypatch):
    """The endpoints run through cache.cached_call, switched off here so every
    test sees its own fixture (see test_api.py)."""
    monkeypatch.setattr(cache, "storage", lambda: None, raising=False)
    monkeypatch.setattr(config, "CACHE_ENABLED", False, raising=False)


def answers(monkeypatch, name, *results):
    """Replaces api.<name>: each call records its args and answers the next
    of `results` (the last one again when they run out)."""
    calls, queue = [], list(results)

    def fake(*args):
        calls.append(args)
        return queue.pop(0) if len(queue) > 1 else queue[0]
    monkeypatch.setattr(api, name, fake)
    return calls


@pytest.fixture
def crawls(monkeypatch):
    """Replaces the crawl: records (website, mode) and answers a small result."""
    seen = []

    def crawl(website, mode="key_pages"):
        seen.append((website, mode))
        return {"domain": website.split("//")[-1], "emails": [{"value": "leasing@example.com"}]}
    monkeypatch.setattr(cc, "get_website_contacts", crawl)
    return seen


def _details_impl(monkeypatch, details, card):
    answers(monkeypatch, "fetch_card", load(card))
    calls = answers(monkeypatch, "fetch_details", load(details))
    answers(monkeypatch, "fetch_scores", load("scores_point.json"))
    answers(monkeypatch, "fetch_reviews", load("reviews_few.json"))
    return cc.with_website_contacts(api.listings_details, "apartments-com", None), calls


def test_details_schema_gains_the_option_off_by_default():
    schema = cc.with_crawl_mode(schemas.ListingsDetailsSchema)
    assert schema().load({"listing_id": "940ms65"}) == {"listing_id": "940ms65", "website_contacts_crawl_mode": "off"}
    assert "website_contacts_crawl_mode" not in schemas.ListingsDetailsSchema().fields


def test_details_are_untouched_unless_asked(monkeypatch, crawls):
    impl, _ = _details_impl(monkeypatch, "details_community.json", "card_community.json")
    out = impl(listing_id="940ms65", website_contacts_crawl_mode="off")
    assert "website_contacts" not in out and out["website"] == "https://www.loyolajunction.com/"
    assert crawls == []


def test_website_contacts_follow_the_website(monkeypatch, crawls):
    impl, calls = _details_impl(monkeypatch, "details_community.json", "card_community.json")
    out = impl(listing_id="940ms65", website_contacts_crawl_mode="homepage")
    keys = list(out)
    assert keys[keys.index("phone"):keys.index("phone") + 3] == ["phone", "website", "website_contacts"]
    assert out["website_contacts"]["emails"] == [{"value": "leasing@example.com"}]
    assert crawls == [("https://www.loyolajunction.com/", "homepage")]
    assert calls == [("940ms65",)]                                   # the crawl mode never reaches the scraper


def test_a_listing_without_a_website_gets_a_null(monkeypatch, crawls):
    impl, _ = _details_impl(monkeypatch, "details_house_by_agent.json", "card_house.json")
    out = impl(listing_id="z4g2cpx", website_contacts_crawl_mode="key_pages")
    assert out["website"] is None and out["website_contacts"] is None and crawls == []
