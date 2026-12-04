"""Offline tests for apartments_com/api.py and the transport's reading of
the site's answers (fetch.py). No network: the fetch calls are replaced by
the raw captures in fixtures/.

    python -m pytest apartments_com/test_api.py -q
"""
import base64
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cache  # noqa: E402
import config  # noqa: E402
from apartments_com import api, fetch, refs, schemas  # noqa: E402
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
NEWEST = refs.REVIEW_SORTS["most_recent"]


def load(name):
    path = os.path.join(FIXTURES, name)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    with gzip.open(path + ".gz", "rt", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture(autouse=True)
def _no_response_cache(monkeypatch):
    """api.py runs through cache.cached_call, switched off here so every test
    sees its own fixture: the hosted service's cache is a database
    (cache.storage; with DATABASE_HOST set these tests would write their
    fixtures into it), the open-source copy's keeps answers in memory
    (config.CACHE_ENABLED)."""
    monkeypatch.setattr(cache, "storage", lambda: None, raising=False)
    monkeypatch.setattr(config, "CACHE_ENABLED", False, raising=False)


def answers(monkeypatch, name, *results):
    """Replaces api.<name>: each call records its args and answers the next
    of `results` (the last one again when they run out); an exception is raised."""
    calls, queue = [], list(results)

    def fake(*args):
        calls.append(args)
        result = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(api, name, fake)
    return calls


def search(**query):
    return api._listings_search(**schemas.ListingsSearchSchema().load(query))


# ---- fetch: reading an answer --------------------------------------------------------------

class _Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text, self.content = status, text, text.encode()

    def json(self):
        return json.loads(self.text)


def test_read_statuses():
    assert fetch._read(_Resp(200, '{"a": 1}'), "x") == {"a": 1}
    assert fetch._read(_Resp(204), "photos", empty=(204,)) is None
    with pytest.raises(fetch.ApartmentsComNotFound) as e:
        fetch._read(_Resp(404, '{"error":"Listing not found"}'), "listing zzzzzzz")
    assert str(e.value) == "listing zzzzzzz not found" and isinstance(e.value, NotFound)
    with pytest.raises(fetch.ApartmentsComUnresolved) as e:
        fetch._read(_Resp(422, '{"error":"Location could not be resolved"}'), "search")
    assert isinstance(e.value, NotFound)
    with pytest.raises(fetch.ApartmentsComBadRequest) as e:
        fetch._read(_Resp(400, ""), "search")
    assert isinstance(e.value, BadRequest)
    for status in (403, 429):
        with pytest.raises(fetch.ApartmentsComBlocked) as e:
            fetch._read(_Resp(status, "<html>Access Denied</html>"), "search")
        assert isinstance(e.value, Blocked) and isinstance(e.value, fetch.ApartmentsComUpstreamError)
    with pytest.raises(fetch.ApartmentsComUpstreamError):
        fetch._read(_Resp(503, ""), "search")
    with pytest.raises(fetch.ApartmentsComUpstreamError):
        fetch._read(_Resp(204), "search")                           # an empty answer where none is expected


def test_read_a_page_where_json_was_expected():
    with pytest.raises(fetch.ApartmentsComBlocked):
        fetch._read(_Resp(200, "<HTML><HEAD><TITLE>Access Denied</TITLE></HEAD></HTML>"), "search")
    with pytest.raises(fetch.ApartmentsComUpstreamError) as e:
        fetch._read(_Resp(200, "<html>maintenance</html>"), "search")
    assert not isinstance(e.value, Blocked)
    with pytest.raises(fetch.ApartmentsComUpstreamError):
        fetch._read(_Resp(200, "[1, 2]"), "search")                 # JSON, but not an object


def test_only_upstream_errors_are_retried(monkeypatch):
    monkeypatch.setattr(fetch.config, "RETRY_BACKOFF", 0, raising=False)
    dropped, tries = [], []
    monkeypatch.setattr(fetch, "_drop_session", lambda: dropped.append(1))

    def refused():
        tries.append(1)
        raise fetch.ApartmentsComBlocked("HTTP 403")
    with pytest.raises(Blocked):
        fetch._retrying(refused)
    assert len(tries) == fetch.config.MAX_RETRIES and dropped       # each retry rides a fresh session

    def unknown():
        tries.append(1)
        raise fetch.ApartmentsComNotFound("listing x not found")
    tries.clear()
    with pytest.raises(NotFound):
        fetch._retrying(unknown)
    assert len(tries) == 1


def test_a_text_the_site_cannot_read_names_no_place(monkeypatch):
    """A bare state code (TX) is a text the site's search box cannot process: its
    answer has no criteria and says Success false. That is no place, not a failure."""
    unreadable = load("location_unreadable.json")
    monkeypatch.setattr(fetch, "_post", lambda *args, **kwargs: unreadable)
    assert fetch.resolve_location("TX") is None
    monkeypatch.setattr(fetch, "_post", lambda *args, **kwargs: {"Success": True})
    with pytest.raises(fetch.ApartmentsComUpstreamError):
        fetch.resolve_location("Austin, TX")                        # any other answer without criteria stays a failure


def test_token_expiry_is_read_from_the_token():
    claims = base64.urlsafe_b64encode(json.dumps({"nbf": 1000, "exp": 87400}).encode()).decode().rstrip("=")
    assert fetch.token_expiry(f"head.{claims}.sig") == 87400 - fetch.TOKEN_EXPIRY_MARGIN
    assert fetch.token_expiry("not-a-token") is None and fetch.token_expiry("") is None


def test_a_failed_token_call_is_an_upstream_error_whatever_its_status(monkeypatch):
    """The token call's 404 / 400 must not reach the caller as "not found" / "bad request"."""
    for status in (404, 400, 422, 503):
        monkeypatch.setattr(fetch, "_send", lambda *args, status=status, **kwargs: _Resp(status, ""))
        with pytest.raises(fetch.ApartmentsComUpstreamError) as e:
            fetch._mint_token("", None)
        assert not isinstance(e.value, (NotFound, BadRequest))
    monkeypatch.setattr(fetch, "_send", lambda *args, **kwargs: _Resp(200, '{"token": "a.b.c"}'))
    assert fetch._mint_token("", None).value == "a.b.c"


def test_search_criteria():
    geography = {"ID": "9jvpq15", "GeographyType": 2}
    assert fetch.search_criteria(3, 2, geography, None, {"MinBeds": 2}, 8) == {
        "Geography": geography, "Listing": {"MinBeds": 2}, "Paging": {"Page": 3}, "SortOption": 2, "Options": 8}
    box = {"south": 30.25, "west": -97.76, "north": 30.29, "east": -97.72}
    assert fetch.search_criteria(box=box) == {
        "Map": {"BoundingBox": {"UpperLeft": {"Latitude": 30.29, "Longitude": -97.76},
                                "LowerRight": {"Latitude": 30.25, "Longitude": -97.72}}},
        "Listing": {}, "Paging": {"Page": 1}, "SortOption": 0, "Options": 0}
    assert fetch.company_geography("dv0gtnl") == {"GeographyType": 16, "ID": "dv0gtnl"}


# ---- search: the site's filters ------------------------------------------------------------

def filters(**query):
    return api.site_filters(schemas.ListingsSearchSchema().load({"location": "Austin, TX", **query}))


def test_site_filters():
    assert filters() == ({}, 0)
    assert filters(min_price="1000", max_price="2000", min_baths="2", pets="dog", specialty="student",
                   min_rating="5", min_sqft="800", max_sqft="1200", keywords="rooftop") == ({
                       "MinRentAmount": 1000, "MaxRentAmount": 2000, "MinBaths": 2, "PetFriendly": 1,
                       "Specialties": 4, "Ratings": 16, "MinSquareFeet": 800, "MaxSquareFeet": 1200,
                       "Keywords": "rooftop"}, 0)
    assert filters(home_types="houses,condos,townhomes", amenities="pool,dishwasher",
                   features="by_owner,3d_tour") == ({"Style": 22, "Amenities": 516}, 2056)


@pytest.mark.parametrize("query, expected", [
    ({"min_beds": "0"}, {}),                                        # at least a studio: every home
    ({"max_beds": "0"}, {"MinBeds": -1, "MaxBeds": -1}),            # studios only
    ({"min_beds": "0", "max_beds": "2"}, {"MinBeds": -1, "MaxBeds": 2}),
    ({"min_beds": "2"}, {"MinBeds": 2}),
    ({"max_beds": "1"}, {"MaxBeds": 1}),
    ({"min_beds": "1", "max_beds": "3"}, {"MinBeds": 1, "MaxBeds": 3}),
    ({"min_beds": "4"}, {"MinBeds": 4}),
])
def test_site_filters_bedrooms(query, expected):
    assert filters(**query)[0] == expected


@pytest.mark.parametrize("query, expected", [
    ({"min_lease_months": "6"}, {"MinLeaseTermsMonths": 6}),
    ({"max_lease_months": "6"}, {"MinLeaseTermsMonths": 1, "MaxLeaseTermsMonths": 6}),   # the site ignores a lone maximum
    ({"min_lease_months": "6", "max_lease_months": "12"}, {"MinLeaseTermsMonths": 6, "MaxLeaseTermsMonths": 12}),
])
def test_site_filters_lease(query, expected):
    assert filters(**query)[0] == expected


# ---- listings/search -----------------------------------------------------------------------

def test_search_by_location(monkeypatch):
    places = answers(monkeypatch, "resolve_location", load("location_city.json")["SearchCriteria"])
    pages = answers(monkeypatch, "fetch_search", load("search_city.json"))
    out = search(location="Austin, TX")
    assert places == [("austin, tx",)]
    criteria, cookie = pages[0]
    assert cookie == "1" and criteria["Geography"]["ID"] == "9jvpq15" and criteria["Paging"] == {"Page": 1}
    assert list(out) == ["location", "link", "title", "listings_count", "units_count", "new_listings_count",
                         "market_snapshot", "listings", "pagination"]
    assert len(out["listings"]) == 40 and out["pagination"]["total_count"] == 700


def test_search_in_canada_sends_the_canadian_cookie(monkeypatch):
    answers(monkeypatch, "resolve_location", load("location_canada.json")["SearchCriteria"])
    pages = answers(monkeypatch, "fetch_search", load("search_canada.json"))
    out = search(location="toronto")
    assert pages[0][1] == "2" and out["location"]["country"] == "CA"
    assert out["listings"][0]["currency"] == "CAD"


def test_search_unknown_location_is_not_found(monkeypatch):
    answers(monkeypatch, "resolve_location", load("location_unknown.json")["SearchCriteria"])
    pages = answers(monkeypatch, "fetch_search", load("search_city.json"))
    with pytest.raises(NotFound) as e:
        search(location="zzqqxxnotaplace")
    assert str(e.value).startswith("location 'zzqqxxnotaplace' not found") and pages == []


def test_search_state_code_is_sent_as_the_state(monkeypatch):
    resolved = answers(monkeypatch, "resolve_location", load("location_city.json")["SearchCriteria"])
    answers(monkeypatch, "fetch_search", load("search_city.json"))
    search(location="OK")
    search(location="Austin, TX")
    assert resolved == [("oklahoma state",), ("austin, tx",)]       # the text the site reads as the state; the rest as typed


def test_search_unreadable_location_is_not_found(monkeypatch):
    answers(monkeypatch, "resolve_location", None)                   # what fetch answers for a text the site cannot read
    pages = answers(monkeypatch, "fetch_search", load("search_city.json"))
    with pytest.raises(NotFound) as e:
        search(location="LA")                                         # Louisiana or Los Angeles: sent as typed
    assert str(e.value).startswith("location 'la' not found") and pages == []       # the place cache keys the text in lower case
    assert "a state or province (Texas or TX)" in str(e.value)


def test_search_page_past_the_end(monkeypatch):
    answers(monkeypatch, "resolve_location", load("location_city.json")["SearchCriteria"])
    answers(monkeypatch, "fetch_search", load("search_past_the_end.json"))
    out = search(location="Austin, TX", page="40")
    assert out["listings"] == [] and out["pagination"]["page"] == 40 and out["pagination"]["total_pages"] == 18


def test_search_refuses_an_answer_for_another_place(monkeypatch):
    """The site answers a body it cannot read with its default place."""
    answers(monkeypatch, "resolve_location", load("location_zip_code.json")["SearchCriteria"])
    answers(monkeypatch, "fetch_search", load("search_city.json"))          # Austin, where 78701 was asked
    with pytest.raises(UpstreamError) as e:
        search(location="78701")
    assert "another place" in str(e.value)


def test_search_refuses_an_answer_that_dropped_a_filter(monkeypatch):
    answers(monkeypatch, "resolve_location", load("location_city.json")["SearchCriteria"])
    answers(monkeypatch, "fetch_search", load("search_city.json"))          # answered without any filter
    with pytest.raises(UpstreamError) as e:
        search(location="Austin, TX", min_beds="2", keywords="rooftop")
    assert str(e.value) == "the site did not apply Keywords, MinBeds"
    with pytest.raises(UpstreamError) as e:
        search(location="Austin, TX", features="new")
    assert str(e.value) == "the site did not apply Options"
    with pytest.raises(UpstreamError) as e:
        search(location="Austin, TX", sort="last_updated")
    assert str(e.value) == "the site did not apply SortOption"


def test_search_by_company(monkeypatch):
    pages = answers(monkeypatch, "fetch_search", load("search_company.json"))
    out = search(company="https://www.apartments.com/pmc/greystar/dv0gtnl/")
    assert len(pages) == 1 and pages[0][1] == "1"
    assert pages[0][0]["Geography"] == {"GeographyType": 16, "ID": "dv0gtnl"}
    assert out["location"]["type"] == "company" and out["pagination"]["total_pages"] == 89


def test_search_by_company_tries_canada_when_the_us_has_nothing(monkeypatch):
    empty = load("search_company_wrong_country.json")               # the Toronto company, asked with cb=1
    found = json.loads(json.dumps(empty))
    found["results"]["hasResults"] = True                           # what cb=2 answers for it
    pages = answers(monkeypatch, "fetch_search", empty, found)
    out = search(company="p7j3ggv")
    assert [cookie for _, cookie in pages] == ["1", "2"]
    assert out["location"]["name"] == "The Daniels Corporation"


def test_search_by_company_empty_in_both_countries_is_an_empty_page(monkeypatch):
    pages = answers(monkeypatch, "fetch_search", load("search_company_wrong_country.json"))
    out = search(company="p7j3ggv")
    assert len(pages) == 2 and out["listings"] == [] and out["pagination"]["total_count"] == 0


def test_search_unknown_company_is_not_found(monkeypatch):
    pages = answers(monkeypatch, "fetch_search", fetch.ApartmentsComUnresolved("search: the site could not place the location"))
    with pytest.raises(NotFound) as e:
        search(company="zzzzzzz")
    assert str(e.value) == "company zzzzzzz not found" and len(pages) == 2


def test_search_by_map_box(monkeypatch):
    pages = answers(monkeypatch, "fetch_search", load("search_map_box.json"))
    out = search(map_box="30.25,-97.76,30.29,-97.72")
    assert len(pages) == 1 and "Geography" not in pages[0][0]
    assert pages[0][0]["Map"]["BoundingBox"]["UpperLeft"] == {"Latitude": 30.29, "Longitude": -97.76}
    assert out["location"]["type"] == "map_area"
    assert out["location"]["bounds"] == {"south": 30.25, "west": -97.76, "north": 30.29, "east": -97.72}
    assert out["pagination"]["total_count"] == 398


def test_search_by_map_box_refuses_another_area(monkeypatch):
    answers(monkeypatch, "fetch_search", load("search_map_box.json"))       # the Austin box
    with pytest.raises(UpstreamError) as e:
        search(map_box="43.64,-79.40,43.67,-79.36")
    assert "another map area" in str(e.value)


# ---- listings/details ----------------------------------------------------------------------

def test_details_puts_the_pieces_together(monkeypatch):
    cards = answers(monkeypatch, "fetch_card", load("card_canada.json"))
    answers(monkeypatch, "fetch_details", load("details_canada.json"))
    scores = answers(monkeypatch, "fetch_scores", load("scores_canada.json"))
    reviews = answers(monkeypatch, "fetch_reviews", load("reviews_few.json"))
    out = api.listings_details(listing_id="dqq3m8j")
    assert cards == [("dqq3m8j",)] and scores == [(43.63878, -79.38982)] and reviews == [("dqq3m8j", NEWEST)]
    assert out["link"] == "https://www.apartments.com/the-quay-tower-iii-toronto-on/dqq3m8j/"
    assert (out["renter_rating"], out["reviews_count"]) == (5.0, 1)         # from the reviews themselves
    assert out["scores"]["walk"] == {"score": 90, "label": "Exceptionally Walkable"} and out["scores"]["sound"] is None
    assert "home_facts" not in out and "building_rating" not in out


def test_details_of_an_unreviewed_listing_skips_the_reviews_call(monkeypatch):
    answers(monkeypatch, "fetch_card", load("card_house.json"))
    answers(monkeypatch, "fetch_details", load("details_house_by_agent.json"))
    answers(monkeypatch, "fetch_scores", load("scores_point.json"))
    reviews = answers(monkeypatch, "fetch_reviews", load("reviews_none.json"))
    out = api.listings_details(listing_id="z4g2cpx")
    assert reviews == [] and out["renter_rating"] is None and out["reviews_count"] == 0
    assert out["scores"]["sound"]["score"] == 61


def test_details_survive_failed_side_calls(monkeypatch):
    answers(monkeypatch, "fetch_card", load("card_canada.json"))
    answers(monkeypatch, "fetch_details", load("details_canada.json"))
    answers(monkeypatch, "fetch_scores", fetch.ApartmentsComBlocked("HTTP 403 for scores"))
    answers(monkeypatch, "fetch_reviews", fetch.ApartmentsComUpstreamError("HTTP 500 for reviews"))
    out = api.listings_details(listing_id="dqq3m8j")
    assert out["scores"] is None
    assert (out["renter_rating"], out["reviews_count"]) == (5, None)        # the site's whole-star rating stays
    # a 404 / 400 of a side call is that call's failure too, never "listing not found" or "bad request"
    answers(monkeypatch, "fetch_scores", fetch.ApartmentsComNotFound("scores of 43.63878,-79.38982 not found"))
    answers(monkeypatch, "fetch_reviews", fetch.ApartmentsComBadRequest("the site rejected reviews of dqq3m8j"))
    out = api.listings_details(listing_id="dqq3m8j")
    assert out["id"] == "dqq3m8j" and out["scores"] is None and (out["renter_rating"], out["reviews_count"]) == (5, None)
    answers(monkeypatch, "fetch_scores", fetch.ApartmentsComBadRequest("the site rejected scores of 43.63878,-79.38982"))
    assert api.listings_details(listing_id="dqq3m8j")["scores"] is None


def test_details_unshown_fields_follow_the_switch(monkeypatch):
    answers(monkeypatch, "fetch_card", load("card_house.json"))
    answers(monkeypatch, "fetch_details", load("details_house_by_agent.json"))
    answers(monkeypatch, "fetch_scores", load("scores_point.json"))
    monkeypatch.setattr(api.config, "APARTMENTS_COM_UNSHOWN_FIELDS", True)
    out = api.listings_details(listing_id="z4g2cpx")
    assert len(out["home_facts"]) == 56 and "building_rating" in out and "overall_rating" in out


def test_details_unknown_listing(monkeypatch):
    answers(monkeypatch, "fetch_card", fetch.ApartmentsComNotFound("listing zzzzzzz not found"))
    answers(monkeypatch, "fetch_details", load("details_unknown.json"))
    with pytest.raises(NotFound) as e:
        api.listings_details(listing_id="zzzzzzz")
    assert str(e.value) == "listing zzzzzzz not found"
    # the detail call's own word for it, should the card ever answer for an id the detail call does not know
    answers(monkeypatch, "fetch_card", load("card_house.json"))
    with pytest.raises(NotFound) as e:
        api.listings_details(listing_id="zzzzzzz")
    assert str(e.value) == "listing zzzzzzz not found"


# ---- listings/reviews ----------------------------------------------------------------------

def test_reviews_pages_are_cut_here(monkeypatch):
    answers(monkeypatch, "fetch_card", {"listingKey": "xn5dr8m", "propertyName": "Cortland Southpark Terraces",
                                        "propertyUrl": "https://www.apartments.com/cortland-southpark-terraces-austin-tx/xn5dr8m/"})
    calls = answers(monkeypatch, "fetch_reviews", load("reviews_many.json"))
    first = api.listings_reviews(listing_id="xn5dr8m", sort=NEWEST, page=1)
    assert calls == [("xn5dr8m", NEWEST)]
    assert list(first) == ["id", "name", "link", "sort", "reviews_count", "renter_rating", "rating_counts",
                           "highlights", "reviews", "pagination"]
    assert (first["id"], first["name"], first["sort"]) == ("xn5dr8m", "Cortland Southpark Terraces", "most_recent")
    assert first["link"] == "https://www.apartments.com/cortland-southpark-terraces-austin-tx/xn5dr8m/"
    assert (first["reviews_count"], first["renter_rating"]) == (73, 4.1)
    assert first["rating_counts"] == {"5": 41, "4": 15, "3": 6, "2": 2, "1": 9}
    assert len(first["reviews"]) == 50 and len(first["highlights"]) == 3
    assert first["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": 2, "total_count": 73}
    second = api.listings_reviews(listing_id="xn5dr8m", sort=NEWEST, page=2)
    assert len(second["reviews"]) == 23 and second["reviews"][0]["id"] != first["reviews"][0]["id"]
    assert {r["id"] for r in first["reviews"]}.isdisjoint(r["id"] for r in second["reviews"])
    past = api.listings_reviews(listing_id="xn5dr8m", sort=NEWEST, page=3)
    assert past["reviews"] == [] and past["reviews_count"] == 73 and past["pagination"]["page"] == 3


def test_reviews_of_a_listing_without_any(monkeypatch):
    answers(monkeypatch, "fetch_card", {"listingKey": "m5qw38j", "propertyName": "Wixby House",
                                        "propertyUrl": "https://www.apartments.com/wixby-house-austin-tx/m5qw38j/"})
    answers(monkeypatch, "fetch_reviews", load("reviews_none.json"))
    out = api.listings_reviews(listing_id="m5qw38j", sort=refs.REVIEW_SORTS["most_helpful"], page=1)
    assert out["reviews"] == [] and out["reviews_count"] == 0 and out["renter_rating"] is None
    assert out["sort"] == "most_helpful" and out["highlights"] == []
    assert out["pagination"] == {"page": 1, "items_per_page": 50, "total_pages": 0, "total_count": 0}


def test_reviews_unknown_listing(monkeypatch):
    answers(monkeypatch, "fetch_card", fetch.ApartmentsComNotFound("listing zzzzzzz not found"))
    calls = answers(monkeypatch, "fetch_reviews", load("reviews_unknown.json"))
    with pytest.raises(NotFound):
        api.listings_reviews(listing_id="zzzzzzz", sort=NEWEST, page=1)
    assert calls == []
    answers(monkeypatch, "fetch_card", load("card_house.json"))
    with pytest.raises(NotFound) as e:
        api.listings_reviews(listing_id="zzzzzzz", sort=NEWEST, page=1)
    assert str(e.value) == "listing zzzzzzz not found"


# ---- listings/photos -----------------------------------------------------------------------

def test_photos(monkeypatch):
    answers(monkeypatch, "fetch_card", load("card_community.json"))
    answers(monkeypatch, "fetch_photos", load("photos_community.json"))
    out = api.listings_photos(listing_id="940ms65")
    assert list(out) == ["id", "name", "link", "photos_count", "photos"]
    assert (out["id"], out["name"], out["photos_count"]) == ("940ms65", "Loyola Junction I", 28)
    assert out["link"] == "https://www.apartments.com/loyola-junction-i-austin-tx/940ms65/"
    assert out["photos"][0]["caption"] == "Building Photo - Loyola Junction I"


def test_photos_unknown_listing(monkeypatch):
    answers(monkeypatch, "fetch_card", load("card_community.json"))
    answers(monkeypatch, "fetch_photos", None)                       # the site's HTTP 204
    with pytest.raises(NotFound) as e:
        api.listings_photos(listing_id="zzzzzzz")
    assert str(e.value) == "listing zzzzzzz not found"
