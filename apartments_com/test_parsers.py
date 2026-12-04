"""Offline tests for apartments_com/parsers.py against the raw captures in
fixtures/ (taken 2026-12-03 and 2026-12-04, untrimmed; the large ones are
kept packed as .json.gz).

    python -m pytest apartments_com/test_parsers.py -q
"""
import gzip
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from apartments_com import parsers  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def load(name):
    """A fixture by its name without .gz: search_city.json reads search_city.json.gz."""
    path = os.path.join(FIXTURES, name)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    with gzip.open(path + ".gz", "rt", encoding="utf-8") as f:
        return json.load(f)


def row(result, listing_id):
    return next(r for r in result["listings"] if r["id"] == listing_id)


def details(name, card=None, **kwargs):
    return parsers.parse_details(load(name), parsers.parse_listing_card(load(card)) if card else None, **kwargs)


# ---- small readers ---------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Studio - 3 bd", (0, 3)), ("1 - 3 bd", (1, 3)), ("2 bd", (2, 2)), ("Studio", (0, 0)),
    ("1 - 2 ba", (1, 2)), ("1.5 ba", (1.5, 1.5)), ("", (None, None)), (None, (None, None)),
])
def test_count_range(text, expected):
    assert parsers.count_range(text) == expected


def test_money_and_lease_readers():
    assert parsers.money_range("Total Monthly Price: $1,098 - $2,438") == [1098, 2438]
    assert parsers.money_range("$18,995") == [18995]
    assert parsers.money_range("Call for Rent") == []
    assert parsers.lease_months("12 Month Lease") == 12 and parsers.lease_months("") is None


def test_phone_is_written_as_the_site_prints_it():
    assert parsers.phone("8645281774") == "(864) 528-1774"
    assert parsers.phone("(512) 812-9840") == "(512) 812-9840"
    assert parsers.phone("+44 20 7946 0958") == "+44 20 7946 0958"
    assert parsers.phone("") is None and parsers.phone(None) is None


def test_city_line():
    assert parsers.split_city_line("Austin, TX 78726") == ("Austin", "TX", "78726")
    assert parsers.split_city_line("Toronto, ON M5A 0Y7") == ("Toronto", "ON", "M5A 0Y7")
    assert parsers.split_city_line("Austin, TX") == ("Austin", "TX", None)
    assert parsers.split_city_line("nowhere") == (None, None, None)


def test_tracking_params_are_cut_from_a_website():
    assert parsers.without_tracking("https://a.com/x?utm_source=apartments&unit=3&rcstdid=Mg") == "https://a.com/x?unit=3"
    assert parsers.without_tracking("https://a.com/?utm_source=x&utm_medium=y") == "https://a.com/"
    assert parsers.without_tracking("https://www.optimalakeview.com/?utm_knock=a&doorway=schedule") == \
        "https://www.optimalakeview.com/?doorway=schedule"                   # every utm_* param, the rest kept
    assert parsers.without_tracking("") is None and parsers.without_tracking(None) is None


def test_notes_months_grades_and_clock():
    assert parsers.note("None") is None and parsers.note(" n/a ") is None and parsers.note(None) is None
    assert parsers.note("<p>No aggressive breeds</p>") == "No aggressive breeds"
    assert parsers.month("Jan 2016") == "2016-01" and parsers.month("Oct 2025") == "2025-10"
    assert parsers.month("2016") is None and parsers.month(None) is None
    assert parsers.school_grades(127) == "PK-5" and parsers.school_grades(896) == "6-8"
    assert parsers.school_grades(15360) == "9-12" and parsers.school_grades(2) == "K"
    assert parsers.school_grades(0) is None and parsers.school_grades(None) is None
    assert parsers.clock("0001-01-01T13:00:00+00:00") == "13:00" and parsers.clock(None) is None
    assert parsers.set_bits(36, parsers.SPECIALTY_BITS) == ["student", "income_restricted"]


# ---- locations ---------------------------------------------------------------------------

def test_location_city():
    place = parsers.parse_location(load("location_city.json")["SearchCriteria"])
    assert place["country"] == "US"
    assert place["geography"]["ID"] == "9jvpq15" and place["geography"]["Display"] == "Austin, TX"
    assert place["geography"]["GeographyType"] == 2                     # sent back to the search as the site wrote it


def test_location_zip_code_and_canada():
    zip_code = parsers.parse_location(load("location_zip_code.json")["SearchCriteria"])
    assert (zip_code["country"], zip_code["geography"]["ID"]) == ("US", "kd21qg8")
    toronto = parsers.parse_location(load("location_canada.json")["SearchCriteria"])
    assert (toronto["country"], toronto["geography"]["ID"]) == ("CA", "ggpfvbz")


def test_location_keeps_the_place_of_a_text_with_filters():
    place = parsers.parse_location(load("location_with_filters.json")["SearchCriteria"])
    assert (place["country"], place["geography"]["Display"]) == ("US", "Denver, CO")
    assert set(place) == {"geography", "country"}                        # the filters the site read are not carried


def test_location_unknown():
    assert parsers.parse_location(load("location_unknown.json")["SearchCriteria"]) is None
    assert parsers.parse_location({}) is None and parsers.parse_location(None) is None


# ---- search ------------------------------------------------------------------------------

def test_search_city_page():
    result = parsers.parse_search(load("search_city.json"), 1)
    assert result["location"] == {
        "id": "9jvpq15", "name": "Austin, TX", "type": "city", "city": "Austin", "state": "TX", "county": "Travis",
        "postal_code": None, "country": "US", "latitude": 30.29612, "longitude": -97.73298,
        "bounds": {"south": 30.07558, "west": -97.93836, "north": 30.51666, "east": -97.52759}}
    assert result["link"] == "https://www.apartments.com/austin-tx/"
    assert result["title"] == "Apartments for Rent in Austin TX"
    assert (result["listings_count"], result["units_count"], result["new_listings_count"]) == (700, 27999, 423)
    assert result["pagination"] == {"page": 1, "items_per_page": 40, "total_pages": 18, "total_count": 700}
    assert len(result["listings"]) == 40
    assert len({r["id"] for r in result["listings"]}) == 40


def test_search_market_snapshot():
    assert parsers.parse_search(load("search_city.json"), 1)["market_snapshot"] == {
        "market": "Austin", "average_rent": 1412, "average_rent_of": "1-Bedroom", "yearly_change_percent": 1,
        "link": "https://www.apartments.com/rent-market-trends/austin-tx/"}
    falling = parsers.parse_search(load("search_canada.json"), 1)["market_snapshot"]
    assert (falling["market"], falling["average_rent"], falling["yearly_change_percent"]) == ("Toronto", 1967, -1)
    for name in ("search_company.json", "search_map_box.json", "search_no_results.json"):
        assert parsers.parse_search(load(name), 1)["market_snapshot"] is None       # a city's first page only
    assert parsers.parse_search(load("search_past_the_end.json"), 40)["market_snapshot"] is None


def test_search_row_of_a_community():
    wixby = row(parsers.parse_search(load("search_city.json"), 1), "m5qw38j")
    assert list(wixby)[:6] == ["id", "link", "name", "unit", "is_nearby", "property_type"]    # identity first
    assert wixby["unit"] is None                                                   # the listing's own card
    assert wixby["link"] == "https://www.apartments.com/wixby-house-austin-tx/m5qw38j/"
    assert wixby["name"] == "Wixby House" and wixby["property_type"] == "apartment_community"
    assert wixby["address"] == {"street": "7905 McKinney Falls Pky", "city": "Austin", "state": "TX",
                                "postal_code": "78744", "country": "US",
                                "full": "7905 McKinney Falls Pky, Austin, TX 78744"}
    assert (wixby["latitude"], wixby["longitude"]) == (30.15471, -97.7296)
    assert wixby["phone"] == "(512) 812-9840"
    assert (wixby["rent_min"], wixby["rent_max"], wixby["currency"]) == (1185, 2350, "USD")
    assert (wixby["beds_min"], wixby["beds_max"], wixby["baths_min"], wixby["baths_max"]) == (0, 2, 1, 2)
    assert wixby["rents_by_beds"] == [
        {"beds": "Studio", "rent": 1185, "is_starting_price": True},
        {"beds": "1 Bed", "rent": 1420, "is_starting_price": True},
        {"beds": "2 Beds", "rent": 1820, "is_starting_price": True}]
    assert wixby["special_offer"] == "3 Months Free"
    assert wixby["amenities"][:3] == ["Pets Allowed", "Fitness Center", "Pool"]
    assert wixby["image"].startswith("https://images1.apartments.com/") and wixby["image"].endswith(".jpg?p=1")
    assert wixby["has_video"] is False and wixby["has_virtual_tour"] is True and wixby["video_link"] is None
    assert wixby["management_company"] == {
        "id": "eds8wlp", "name": "Roers Companies", "link": "https://www.apartments.com/pmc/roers-companies/eds8wlp/",
        "logo": "https://images1.apartments.com/i2/fCl_9BYANeIAKAbiw3dm5DxdqQQNr3Xer5dlvMzfUY4/110/roers-companies-logo.png"}
    assert wixby["is_for_rent_by_owner"] is False and wixby["listed_by"] is None and wixby["building"] is None


def test_search_rows_all_carry_the_same_keys_and_the_basics():
    result = parsers.parse_search(load("search_city.json"), 1)
    keys = list(result["listings"][0])
    for r in result["listings"]:
        assert list(r) == keys
        assert r["id"] and r["link"].endswith(f"/{r['id']}/") and r["name"]
        assert r["address"]["city"] and r["address"]["state"] and r["address"]["postal_code"]
        assert r["latitude"] and r["longitude"] and r["currency"] == "USD"
        assert isinstance(r["amenities"], list) and isinstance(r["rents_by_beds"], list)
    # a card that says "Call for Rent" has no rent, and says so with nulls
    quiet = row(result, "vsqwbgg")
    assert quiet["rent_min"] is None and quiet["rent_max"] is None and quiet["total_monthly_price_min"] is None


def test_search_total_monthly_price_and_its_base_rents():
    mason = row(parsers.parse_search(load("search_company.json"), 1), "1p0dtr5")
    assert (mason["rent_min"], mason["rent_max"]) == (1544, 2550)                           # base rent, from the map pin
    assert (mason["total_monthly_price_min"], mason["total_monthly_price_max"]) == (1766, 2772)
    assert mason["monthly_fees_note"] == ("Prices include base rent and required monthly fees of $221. "
                                          "Variable costs based on usage may apply.")
    assert len(mason["base_rents_by_beds"]) == 3 and mason["base_rents_by_beds"][0]["rent"] == 1544
    assert mason["lease_months"] == 12


def test_search_page_past_the_end_is_an_empty_page():
    payload = load("search_past_the_end.json")           # page 40 was asked, the site answered its last page, 18
    result = parsers.parse_search(payload, 40)
    assert result["listings"] == []
    assert result["pagination"] == {"page": 40, "items_per_page": 40, "total_pages": 18, "total_count": 700}
    last = parsers.parse_search(payload, 18)
    assert len(last["listings"]) == 20 and last["pagination"]["page"] == 18
    assert last["listings"][0]["id"] == "z7ngvkz" and last["listings"][0]["specialties"] == ['income_restricted']


def test_search_no_results():
    result = parsers.parse_search(load("search_no_results.json"), 1)
    assert result["listings"] == [] and result["listings_count"] == 0 and result["units_count"] == 0
    assert result["pagination"] == {"page": 1, "items_per_page": 40, "total_pages": 0, "total_count": 0}
    assert result["location"]["name"] == "Austin, TX"                    # the place is still named
    assert result["link"] == "https://www.apartments.com/austin-tx/?kw=zzqqxxnotaword"    # the search's own address


def test_search_company():
    payload = load("search_company.json")
    result = parsers.parse_search(payload, 1)
    assert result["location"]["type"] == "company" and result["location"]["name"] == "Greystar"
    assert result["location"]["id"] == parsers.search_geography_id(payload) == "dv0gtnl"
    assert result["link"] == "https://www.apartments.com/property-management/greystar/dv0gtnl/"
    assert result["pagination"] == {"page": 1, "items_per_page": 40, "total_pages": 89, "total_count": 3531}
    assert {r["management_company"]["id"] for r in result["listings"]} == {"dv0gtnl"}
    assert len({r["address"]["state"] for r in result["listings"]}) > 1          # a company's listings span states


def test_search_company_in_the_other_country_is_empty():
    result = parsers.parse_search(load("search_company_wrong_country.json"), 1)     # a Toronto company asked with cb=1
    assert result["listings"] == [] and result["pagination"]["total_count"] == 0
    assert result["location"]["name"] == "The Daniels Corporation"


def test_search_map_box():
    payload = load("search_map_box.json")
    result = parsers.parse_search(payload, 1)
    assert parsers.search_geography_id(payload) is None
    assert result["location"]["id"] is None and result["location"]["name"] is None
    assert result["location"]["country"] == "US"
    assert result["link"] == "https://www.apartments.com/?bb=oo-71nmoqJ--ni6D"
    assert result["pagination"] == {"page": 1, "items_per_page": 40, "total_pages": 10, "total_count": 398}
    pressler = row(result, "2ewy8zc")                    # no schema.org block in a map answer: the card and pin alone
    assert pressler["address"]["postal_code"] == "78703" and pressler["phone"] == "(844) 873-3310"
    assert pressler["video_link"] == "https://vapi.costargroup.com/video/play/7i8p5l?source=180"
    assert pressler["has_video"] is True


def test_search_featured_units():
    """A unit the site features gets a card of its own beside its listing's card,
    with the same id: the row names the unit and carries the unit's own rent."""
    result = parsers.parse_search(load("search_featured_unit.json"), 1)          # ZIP 78701, Austin
    listing, unit = [r for r in result["listings"] if r["id"] == "ltbdp7e"]
    assert listing["unit"] is None and listing["name"] == "The Residences at ATX Tower"
    assert (listing["rent_min"], listing["rent_max"], listing["beds_min"], listing["beds_max"]) == (2347, 8734, 0, 3)
    assert unit["unit"] == "2505" and unit["name"] == "Unit 2505 at The Residences at ATX Tower"
    assert (unit["rent_min"], unit["rent_max"]) == (3514, 3514)                    # the unit's base rent, not the range
    assert (unit["total_monthly_price_min"], unit["total_monthly_price_max"]) == (3924, 3924)
    assert (unit["beds_min"], unit["baths_min"], unit["sqft"]) == (1, 1, 789)
    assert unit["link"] == listing["link"] == "https://www.apartments.com/the-residences-at-atx-tower-austin-tx/ltbdp7e/"
    units = {r["id"]: r["unit"] for r in result["listings"] if r["unit"]}
    assert units == {"ltbdp7e": "2505", "kr5xtr8": "811", "gbsz2zw": "320", "cwx9gdf": "0207"}
    assert len(result["listings"]) == 44                                           # 40 listings and 4 of their units


def test_search_nearby_rentals_are_marked():
    """Few five-star listings in Palo Alto: the site adds 25 from around it under
    "More Rentals Near Palo Alto, CA". They stay, marked, and count in the total."""
    result = parsers.parse_search(load("search_nearby.json"), 1)
    rows = result["listings"]
    nearby = [r for r in rows if r["is_nearby"]]
    assert len(rows) == 36 and len(nearby) == 25 and result["pagination"]["total_count"] == 35
    assert rows.index(nearby[0]) == 11 and all(r["is_nearby"] for r in rows[11:])     # every card under the heading
    assert nearby[0]["id"] == "163qzv7"
    assert {r["address"]["city"] for r in rows[:11]} == {"Palo Alto", "Mountain View", "Menlo Park"}  # the place's own area
    assert nearby[0]["address"]["city"] == "San Jose"
    assert result["link"] == "https://www.apartments.com/palo-alto-ca/?rt=5"
    assert not any(r["is_nearby"] for r in parsers.parse_search(load("search_city.json"), 1)["listings"])


def test_search_canada():
    result = parsers.parse_search(load("search_canada.json"), 1)
    assert result["location"]["country"] == "CA" and result["location"]["name"] == "Toronto, ON"
    assert result["link"] == "https://www.apartments.com/toronto-on/"    # without what was typed in the search box
    quay = row(result, "dqq3m8j")
    assert quay["currency"] == "CAD" and quay["address"]["country"] == "CA"
    assert quay["address"]["postal_code"] == "M5V 3J3" and quay["address"]["state"] == "ON"
    assert (quay["rent_min"], quay["total_monthly_price_min"]) == (2256, 2258)
    assert {r["currency"] for r in result["listings"]} == {"CAD"}
    crossways = row(result, "sf18345")                   # the card prints "$1,499 - $2,999"; its map pin says 1498 / 2998
    assert (crossways["rent_min"], crossways["rent_max"]) == (1499, 2999)
    assert crossways["rents_by_beds"][0] == {"beds": "Studio", "rent": 1499, "is_starting_price": True}
    assert crossways["total_monthly_price_min"] is None


def test_search_single_homes_by_owner():
    result = parsers.parse_search(load("search_by_owner.json"), 1)
    assert result["title"] == "For Rent by Private Owner in Austin TX"
    assert {r["property_type"] for r in result["listings"]} == {"house", "townhome", "condo", "apartment", "room"}
    assert all(r["is_for_rent_by_owner"] for r in result["listings"])
    home = row(result, "3crvnkg")
    assert home["property_type"] == "townhome" and home["listed_by"] == "Simon Page"
    assert home["management_company"] is None and home["sqft"] == 975
    assert (home["beds_min"], home["beds_max"], home["baths_min"]) == (2, 2, 2)
    assert home["has_online_application"] is True and home["lease_months"] == 12
    house = row(result, "13rm6z6")                       # its price box reads "3 Beds, 2 Baths, 1,200 sq ft"
    assert house["rents_by_beds"] == [{"beds": "3 Beds", "rent": 2450, "is_starting_price": False}]
    assert (house["beds_min"], house["baths_min"], house["sqft"]) == (3, 2, 1200)
    in_a_building = next(r for r in result["listings"] if r["building"])
    assert in_a_building["building"] == {
        "name": "Waterford Condos", "link": "https://www.apartments.com/building/waterford-condos-austin-tx/rjgr6x2/"}


# ---- the listing card --------------------------------------------------------------------

def test_listing_card():
    assert parsers.parse_listing_card(load("card_community.json")) == {
        "id": "940ms65", "link": "https://www.apartments.com/loyola-junction-i-austin-tx/940ms65/",
        "name": "Loyola Junction I", "address": "6525 Ed Bluestein Blvd, Austin, TX 78724",
        "image": "https://images1.apartments.com/i2/sQ9kgyL8WweUBvvYJA6fEHO0b4R2cQdbGMNxtLJ1Woc/117/image.jpg",
        "special_offer": "12 Weeks Free", "has_video": True, "has_3d_tour": True}
    house = parsers.parse_listing_card(load("card_house.json"))
    assert house["name"] == "6409 Alleyton Dr" and house["special_offer"] is None and house["has_video"] is False
    assert parsers.parse_listing_card(load("card_canada.json"))["link"].endswith("-toronto-on/dqq3m8j/")
    assert set(parsers.parse_listing_card({}).values()) == {None}


# ---- details -----------------------------------------------------------------------------

def test_details_community():
    d = details("details_community.json", "card_community.json")
    assert list(d)[:4] == ["id", "link", "name", "property_type"]
    assert d["id"] == "940ms65" and d["name"] == "Loyola Junction I"
    assert d["link"] == "https://www.apartments.com/loyola-junction-i-austin-tx/940ms65/"
    assert d["property_type"] == "apartment_community" and d["is_room_for_rent"] is False
    assert d["description"].startswith("Experience Loyola Junction") and "<" not in d["description"]
    assert d["address"] == {
        "street": "6525 Ed Bluestein Blvd", "unit": None, "city": "Austin", "state": "TX", "postal_code": "78724",
        "country": "US", "county": "Travis", "full": "6525 Ed Bluestein Blvd, Austin, TX 78724",
        "neighborhood": "Northeast Austin", "market": "Austin"}
    assert (d["latitude"], d["longitude"]) == (30.30413, -97.65978)
    assert d["phone"] == "(864) 528-1774" and d["website"] == "https://www.loyolajunction.com/"
    assert d["image"].endswith("/117/image.jpg") and d["has_video"] is True and d["has_3d_tour"] is True
    assert (d["rent_min"], d["rent_max"]) == (1243, 2257)
    assert (d["total_monthly_price_min"], d["total_monthly_price_max"]) == (1353, 2367)
    assert (d["required_monthly_fees_min"], d["required_monthly_fees_max"]) == (110, 110)

    assert d["currency"] == "USD" and d["lease_terms"] == "7 - 18 Month Leases"
    assert (d["beds_min"], d["beds_max"], d["baths_min"], d["baths_max"]) == (1, 2, 1, 2)
    assert (d["sqft_min"], d["sqft_max"]) == (547, 1240)
    assert d["special_offer"] == {
        "label": "12 Weeks Free", "title": "Your Move Comes With a Bonus!",
        "text": "Enjoy UP TO 10-12 WEEKS FREE RENT on all units! *Terms & Restrictions Apply", "terms": None,
        "expires_on": "2026-12-06"}
    assert d["renter_rating"] == 5 and d["reviews_count"] is None and d["scores"] is None       # filled by api.py
    assert (d["year_built"], d["units_count"], d["stories_count"]) == (2025, 396, 3)
    assert d["is_new_construction"] is True and d["is_for_rent_by_owner"] is False
    assert d["management_company"] == {
        "id": "9p24s85", "name": "Gallery Residential",
        "link": "https://www.apartments.com/pmc/gallery-residential/9p24s85/",
        "logo": "https://images1.apartments.com/i2/4K9BORJVRe_ina6I0BVtMwEz2y56syAVweg29d6KeZQ/110/image.png"}
    assert d["agent"] is None and d["updated_at"] == "2026-12-04T03:04:16Z"
    assert "building_rating" not in d and "overall_rating" not in d and "home_facts" not in d


def test_details_apply_links_lose_their_tracking():
    raw = load("details_community.json")
    unit = next(r for r in raw["ListingDetail"]["Rentals"] if r.get("ApplyNowUrl"))
    unit["ApplyNowUrl"] = ("http://liverevela.securecafe.com/onlineleasing/revela-1/oleapplication.aspx?stepname=RentalOptions"
                           "&UnitID=30164429&src=3&rcstdid=OQ%3d%3d-o6qee6pfj48%3d")                   # as Revela's
    links = [u["apply_link"] for p in parsers.parse_details(raw)["floor_plans"] for u in p["units"]]
    assert ("http://liverevela.securecafe.com/onlineleasing/revela-1/oleapplication.aspx?stepname=RentalOptions"
            "&UnitID=30164429&src=3") in links


def test_details_monthly_fees_in_cents():
    raw = load("details_community.json")
    raw["ListingDetail"]["TotalPropertyFeeMin"] = raw["ListingDetail"]["TotalPropertyFeeMax"] = 33.11999989    # as Revela's
    d = parsers.parse_details(raw)
    assert (d["required_monthly_fees_min"], d["required_monthly_fees_max"]) == (33.12, 33.12)
    raw["ListingDetail"]["TotalPropertyFeeMin"] = 0
    assert parsers.parse_details(raw)["required_monthly_fees_min"] is None


def test_details_office_hours_run_monday_to_sunday():
    hours = details("details_community.json")["office_hours"]
    assert [h["day"] for h in hours] == ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    assert hours[0] == {"day": "monday", "opens": "08:30", "closes": "17:30", "is_closed": False,
                        "is_by_appointment": False}
    closed = details("details_income_restricted.json")["office_hours"][-1]
    assert closed == {"day": "sunday", "opens": None, "closes": None, "is_closed": True, "is_by_appointment": False}


def test_details_floor_plans_hold_their_units():
    d = details("details_community.json")
    assert (d["floor_plans_count"], d["units_listed_count"]) == (22, 30)
    assert sum(len(p["units"]) for p in d["floor_plans"]) == 30
    plan = next(p for p in d["floor_plans"] if p["id"] == "zcecjwx")
    assert plan["name"] == "2A5-HC" and (plan["beds"], plan["baths"]) == (1, 1)
    assert (plan["rent_min"], plan["rent_max"]) == (1243, 1443)
    assert (plan["total_monthly_price_min"], plan["total_monthly_price_max"]) == (1353, 1553)
    assert (plan["sqft_min"], plan["sqft_max"]) == (554, 554)
    assert plan["availability"] == "available" and plan["available_on"] == "2026-12-03" and plan["lease_months"] == 12
    assert "Granite Countertops" in plan["amenities"]
    unit = plan["units"][0]
    assert list(unit)[:2] == ["id", "number"] and (unit["id"], unit["number"]) == ("h2bvth2", "16-16101")
    assert unit["rent_min"] == 1243 and unit["apply_link"].startswith("https://loyolajunctiontx.prospectportal.com/")
    assert "name" not in unit


def test_details_fee_table():
    fees = details("details_community.json")["fees"]
    assert list(fees) == ["one_time", "utilities_and_essentials", "pets", "parking", "storage", "add_ons",
                          "situational", "disclaimer"]
    assert fees["one_time"][0] == {
        "name": "Application Fee", "applies_to": None, "amount": 49, "amount_min": None, "amount_max": None,
        "percent_of_rent": None, "amount_text": "$49", "frequency": "one_time", "due_at": "application",
        "is_required": True, "is_refundable": False, "is_paid_to_third_party": False, "max_count": None,
        "weight_limit_lbs": None, "comments": "Charged per applicant.", "restrictions": None, "disclaimer": None}
    trash = fees["utilities_and_essentials"][0]
    assert (trash["name"], trash["amount"], trash["amount_text"], trash["frequency"]) == (
        "Valet Trash Fee", 35, "$35 / mo", "monthly")
    assert fees["pets"][0]["applies_to"] == "Dogs" and fees["parking"][0]["amount"] == 175
    assert fees["disclaimer"].startswith("Based on community-supplied data")
    for section in list(fees)[:-1]:
        for fee in fees[section]:
            assert fee["name"] and list(fee) == list(fees["one_time"][0])


def test_details_policies_amenities_and_schools():
    d = details("details_community.json")
    cats = d["pet_policies"][0]
    assert (cats["pet"], cats["fee_min"], cats["monthly_rent"], cats["max_pets"]) == ("cats", 400, 25, 2)
    assert cats["is_interview_required"] is False and cats["restrictions"] is None
    assert [p["type"] for p in d["parking"]] == ["Garage Lot", "Other"]
    assert d["storage"] == [{"type": "Storage Unit", "rent": None, "deposit": None, "comments": None}]
    assert d["amenities"][0] == {"category": "Building", "group": "Services", "items": [
        "Community-Wide WiFi", "Controlled Access", "Property Manager on Site", "24 Hour Access",
        "Trash Pickup - Door to Door", "Online Services", "Planned Social Activities", "Key Fob Entry"]}
    assert all(group["items"] for group in d["amenities"])
    school = d["schools"][0]
    assert school == {
        "name": "Jordan Elementary School", "type": "public", "level": "elementary", "grades": "PK-5",
        "students_count": 492, "rating": 1, "district": "Austin Independent School District",
        "is_attendance_zone": True, "address": "6711 Johnny Morris Road", "city": "Austin", "state": "TX",
        "latitude": 30.30122, "longitude": -97.64701,
        "link": "https://www.greatschools.org/texas/austin/594-Jordan-Elementary-School/"}
    assert "phone" not in school


def test_details_income_restricted():
    d = details("details_income_restricted.json")
    assert d["name"] == "Cedar Park Townhomes- Income Restricted" and d["specialties"] == ["income_restricted"]
    assert d["income_limits"][:2] == [{"persons": 1, "annual_income": 42180}, {"persons": 2, "annual_income": 48240}]
    assert len(d["income_limits"]) == 6
    assert d["special_offer"] == {"label": "Specials", "title": None,
                                  "text": "Call Today– Limited-Time Specials Ending Soon!", "terms": None,
                                  "expires_on": None}
    assert d["parking"][1] == {"type": "Garage Lot", "is_assigned": True, "spaces_count": 1, "rent_min": 125,
                               "rent_max": 125, "comments": None}
    assert d["website"] == "https://knockrentals.com/community/17ef16f6b2b911f1"     # utm_knock=a is tracking too
    assert d["link"] is None and d["image"] is None                     # no card given: the keys stay, null


def test_details_house_listed_by_an_agent():
    d = details("details_house_by_agent.json", "card_house.json")
    assert d["name"] == "6409 Alleyton Dr" and d["property_type"] == "house"
    assert d["link"] == "https://www.apartments.com/6409-alleyton-dr-austin-tx/z4g2cpx/"
    assert d["agent"] == {
        "id": "rwhfp32", "name": "Sam Archer", "first_name": "Sam", "last_name": "Archer",
        "link": "https://www.homes.com/real-estate-agents/Sam-Archer/rwhfp32",
        "photo": "https://images1.apartments.com/i2/9zPLm5vccre-oVqrb6r0B08Kyi0s534KOtSG8OWYt34/110/image.jpg",
        "bio": None}
    assert d["management_company"] == {"id": None, "name": "RAM Austin Property Management", "link": None,
                                       "logo": None}
    assert (d["rent_min"], d["beds_min"], d["baths_min"], d["sqft_min"]) == (2750, 3, 2, 1694)
    assert d["floor_plans_count"] == 1 and d["floor_plans"][0]["id"] is None and d["floor_plans"][0]["units"] == []
    assert d["renter_rating"] is None and d["reviews_count"] == 0
    assert d["office_hours"] == [] and d["schools"] == [] and d["income_limits"] == []
    assert [p["type"] for p in d["parking"]] == ["Garage Lot", "Garage - Attached"]


def test_details_unshown_fields_only_behind_the_switch():
    plain = details("details_house_by_agent.json")
    assert "home_facts" not in plain and "building_rating" not in plain
    full = details("details_house_by_agent.json", unshown=True)
    assert list(full)[-3:] == ["building_rating", "overall_rating", "home_facts"]
    assert full["home_facts"][:2] == [{"name": "application_fee", "value": 65},
                                      {"name": "assessor_parcel_number", "value": "02052602030000"}]
    assert len(full["home_facts"]) == 56
    rated = details("details_income_restricted.json", unshown=True)
    assert (rated["building_rating"], rated["overall_rating"]) == (4, 3.9)
    assert {k: v for k, v in full.items() if k in plain} == plain       # the switch only adds


def test_details_room_for_rent():
    d = details("details_room.json")
    assert d["is_room_for_rent"] is True and d["property_type"] == "house"
    assert d["name"] == "7900 Bramble Bush Dr" and d["rent_min"] == 350
    assert d["website"] == "https://bungalow.com/rooms-for-rent/austin/876b40fc-9a52-4ce3-a3bb-931d69ef5b00/"
    assert d["agent"] is None                       # "Bungalow" as a first name is the company, not a person
    assert d["management_company"]["name"] == "Bungalow"
    assert len(d["schools"]) == 6 and d["sqft_min"] is None


def test_details_townhome_by_owner():
    d = details("details_townhome_by_owner.json")
    assert d["property_type"] == "townhome" and d["is_for_rent_by_owner"] is True
    assert d["agent"] == {"id": None, "name": "Simon Page", "first_name": "Simon", "last_name": "Page", "link": None,
                          "photo": None, "bio": None}
    assert d["management_company"] is None
    assert (d["rent_min"], d["rent_max"], d["units_listed_count"]) == (2150, 2250, 2)
    assert [len(p["units"]) for p in d["floor_plans"]] == [1, 1]        # two units, no floor plan of their own
    assert len(d["utilities_included"]) == 2 and d["has_online_application"] is True
    assert d["fees"]["disclaimer"] is None and d["fees"]["one_time"] == []


def test_details_sparse():
    d = details("details_sparse.json")
    assert d["id"] == "l042lze" and d["name"] == "3109 Hemphill Park"
    assert d["website"] is None and d["apply_link"] is None and d["special_offer"] is None
    assert d["year_built"] is None and d["stories_count"] is None and d["lease_terms"] is None
    assert d["languages"] == [] and d["office_hours"] == [] and d["storage"] == [] and d["schools"] == []
    assert d["floor_plans"][0]["available_on"] == "2027-08-05"
    assert list(d) == list(details("details_community.json"))           # every key, whatever the listing has


def test_details_canada():
    d = details("details_canada.json", "card_canada.json")
    assert d["currency"] == "CAD" and d["address"]["country"] == "CA" and d["address"]["postal_code"] == "M5V 3J3"
    assert d["address"]["market"] is None and d["website"] == "https://www.quayrentals.ca/"
    assert d["leasing_office_address"] == "350 Queens Quay W, Toronto, ON M5V 3A7"
    assert (d["beds_min"], d["beds_max"]) == (0, 2)                      # a "Bachelor" plan is a studio
    assert d["floor_plans"][0]["name"] == "Bachelor" and d["floor_plans"][0]["beds"] == 0
    assert d["special_offer"]["label"] == "1 Month Free"
    assert len(d["schools"]) == 12 and d["schools"][0]["grades"] == "K-5" and d["schools"][0]["rating"] is None
    assert d["pet_policies"][0]["fee_min"] == 0                          # a fee of zero is said, not dropped


def test_details_unknown_listing():
    assert parsers.parse_details(load("details_unknown.json")) is None
    assert parsers.parse_details({}) is None and parsers.parse_details(None) is None


def test_listing_point():
    assert parsers.listing_point(details("details_community.json")) == (30.30413, -97.65978)
    assert parsers.listing_point({"latitude": None, "longitude": -97.0}) is None


# ---- scores ------------------------------------------------------------------------------

def test_scores():
    assert parsers.parse_scores(load("scores_point.json")) == {
        "walk": {"score": 10, "label": "Not Walkable"},
        "transit": {"score": 20, "label": "Limited Public Transit"},
        "drive": {"score": 100, "label": "Exceptionally Drivable"},
        "bike": {"score": 40, "label": "Fairly Bikeable"},
        "sound": {"score": 61, "label": "Busy", "traffic": "Busy", "airport": "Calm", "businesses": "Calm"}}


def test_scores_without_a_sound_score():
    scores = parsers.parse_scores(load("scores_canada.json"))           # the site writes "-" for it in Canada
    assert scores["sound"] is None and scores["walk"] == {"score": 90, "label": "Exceptionally Walkable"}
    assert parsers.parse_scores({}) is None and parsers.parse_scores(None) is None


# ---- reviews -----------------------------------------------------------------------------

def test_reviews_many():
    parsed = parsers.parse_reviews(load("reviews_many.json"))
    assert parsed["name"] == "Cortland Southpark Terraces" and len(parsed["reviews"]) == 73
    first = parsed["reviews"][0]
    assert first == {
        "id": "27cttlb", "title": "Lovely Community",
        "text": "Love the team they care a lot about the residents Kat gave me a great tour!", "rating": 5,
        "author": "Gabriel O.", "date": "2025-12-23", "published_at": "2025-12-23T23:16:08Z",
        "is_verified_renter": False, "helpful_count": 0, "not_helpful_count": 0, "language": "en-US",
        "responses": [first["responses"][0]]}
    assert first["responses"][0]["id"] == "r8vwx43" and first["responses"][0]["published_at"] == "2025-12-24T22:31:38Z"
    assert first["responses"][0]["text"].startswith("Thank you so much for sharing this!")
    assert [(h["label"], h["id"]) for h in parsed["highlights"]] == [
        ("Most Positive Review", "27cttlb"), ("Most Recent Review", "27cttlb"), ("Most Helpful Review", "0tmcbg2")]
    assert parsers.rating_summary(parsed["reviews"]) == {
        "average": 4.1, "counts": {"5": 41, "4": 15, "3": 6, "2": 2, "1": 9}}
    assert all(list(r) == list(first) for r in parsed["reviews"])


def test_reviews_few():
    parsed = parsers.parse_reviews(load("reviews_few.json"))
    assert parsed["name"] == "The Quay - Tower III" and len(parsed["reviews"]) == 1
    only = parsed["reviews"][0]
    assert only["helpful_count"] == 4 and only["responses"] == [] and "\n\n" in only["text"]
    assert parsers.rating_summary(parsed["reviews"])["average"] == 5.0


def test_reviews_none_and_unknown():
    none = parsers.parse_reviews(load("reviews_none.json"))             # a listing nobody has reviewed
    assert none == {"name": "Wixby House", "reviews": [], "highlights": []}
    assert parsers.rating_summary([]) == {"average": None, "counts": {"5": 0, "4": 0, "3": 0, "2": 0, "1": 0}}
    assert parsers.parse_reviews(load("reviews_unknown.json")) is None  # an id the site does not know
    assert parsers.parse_reviews({}) is None


# ---- photos ------------------------------------------------------------------------------

def test_photos():
    photos = parsers.parse_photos(load("photos_community.json"))
    assert len(photos) == 28
    assert photos[0] == {
        "link": ("https://images1.apartments.com/i2/5VMl5j7E0ojSyMs_5j1aybYJthNlyco6IUCqciMlphY/118/"
                 "loyola-junction-i-austin-tx-building-photo.jpg"),
        "caption": "Building Photo - Loyola Junction I", "description": None}
    assert len(parsers.parse_photos(load("photos_house.json"))) == 33
    assert parsers.parse_photos({}) == [] and parsers.parse_photos(None) == []
