"""Offline tests for the /apartments-com/* request schemas and the reference
resolvers.

    python -m pytest apartments_com/test_schemas.py -q
"""
import os
import sys
from datetime import date, timedelta

import pytest
from marshmallow import ValidationError

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from apartments_com import refs, schemas  # noqa: E402
from schema_fields import load_query  # noqa: E402

LISTING_LINK = "https://www.apartments.com/loyola-junction-i-austin-tx/940ms65/"
COMPANY_LINK = "https://www.apartments.com/pmc/gallery-residential/9p24s85/"
NEXT_MONTH = (date.today() + timedelta(days=30)).isoformat()


def search(**query):
    return schemas.ListingsSearchSchema().load(query)


def search_error(**query):
    with pytest.raises(ValidationError) as e:
        search(**query)
    return e.value.normalized_messages()


# ---- refs --------------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("940ms65", "940ms65"),
    (" 940MS65 ", "940ms65"),
    (LISTING_LINK, "940ms65"),
    (LISTING_LINK + "#reviewsSection", "940ms65"),
    (LISTING_LINK.rstrip("/") + "?utm_source=share", "940ms65"),
    ("www.apartments.com/6409-alleyton-dr-austin-tx/z4g2cpx/", "z4g2cpx"),
    ("//www.apartments.com/wixby-house-austin-tx/m5qw38j", "m5qw38j"),
    ("http://apartments.com/the-quay-tower-iii-toronto-on/dqq3m8j/", "dqq3m8j"),
])
def test_resolve_listing(value, expected):
    assert refs.resolve_listing(value) == expected


@pytest.mark.parametrize("value", [
    "", "940ms6", "940ms655", "940-ms65", "loyola junction", "https://www.apartments.com/",
    "https://www.apartments.com/austin-tx/", COMPANY_LINK, "https://www.apartments.com/940ms65/",
    "https://www.apartments.com/property-management/greystar/dv0gtnl/",
    "https://www.zillow.com/loyola-junction-i-austin-tx/940ms65/", "https://example.com/x/940ms65/",
])
def test_resolve_listing_rejects(value):
    with pytest.raises(ValueError) as e:
        refs.resolve_listing(value)
    assert "apartments.com" in str(e.value)


@pytest.mark.parametrize("value, expected", [
    ("9p24s85", "9p24s85"), (" DV0GTNL ", "dv0gtnl"), (COMPANY_LINK, "9p24s85"),
    ("www.apartments.com/pmc/greystar/dv0gtnl", "dv0gtnl"),
    ("https://www.apartments.com/property-management/greystar/dv0gtnl/", "dv0gtnl"),     # a company search's own `link`
])
def test_resolve_company(value, expected):
    assert refs.resolve_company(value) == expected


@pytest.mark.parametrize("value", ["", "greystar", LISTING_LINK, "https://www.apartments.com/pmc/greystar/",
                                   "https://example.com/pmc/greystar/dv0gtnl/"])
def test_resolve_company_rejects(value):
    with pytest.raises(ValueError) as e:
        refs.resolve_company(value)
    assert "apartments.com" in str(e.value)


def test_resolve_map_box():
    assert refs.resolve_map_box("30.25,-97.76,30.29,-97.72") == {
        "south": 30.25, "west": -97.76, "north": 30.29, "east": -97.72}
    assert refs.resolve_map_box(" 43.64 , -79.40 , 43.67 , -79.36 ")["north"] == 43.67


@pytest.mark.parametrize("value", [
    "", "30.25,-97.76,30.29", "a,b,c,d", "30.29,-97.76,30.25,-97.72",       # north below south
    "30.25,-97.72,30.29,-97.76",                                             # east left of west
    "91,-97.76,92,-97.72", "30.25,-181,30.29,-97.72", "30.25,-97.76,30.29,-97.72,1",
])
def test_resolve_map_box_rejects(value):
    with pytest.raises(ValueError) as e:
        refs.resolve_map_box(value)
    assert "south,west,north,east" in str(e.value)


@pytest.mark.parametrize("value, expected", [
    ("TX", "Texas"), ("tx", "Texas"), (" ny ", "New York"), ("DC", "Washington, DC"), ("ON", "Ontario"),
    ("OK", "Oklahoma State"), ("Oklahoma", "Oklahoma State"), ("WY", "Wyoming State"),
    ("wyoming", "Wyoming State"), ("NB", "New Brunswick Province"), ("New  Brunswick", "New Brunswick Province"),
    ("LA", "LA"), ("YT", "YT"),                                                   # left as typed: see PLACE_TEXTS
    ("Austin, TX", "Austin, TX"), ("Texas", "Texas"), ("78701", "78701"),
])
def test_place_text(value, expected):
    assert refs.place_text(value) == expected


def test_every_state_and_province_code_is_read():
    codes = {key for key in refs.PLACE_TEXTS if len(key) == 2}
    assert len(codes) == 50 + 12              # 49 states (LA left out) + DC, 12 provinces and territories (YT left out)


def test_company_link_and_bits():
    assert refs.company_link("9p24s85", "Gallery Residential") == COMPANY_LINK
    assert refs.company_link("9p24s85") == "https://www.apartments.com/pmc/company/9p24s85/"
    assert refs.company_link(None, "Gallery Residential") is None
    assert refs.bits(["pool", "dishwasher"], refs.AMENITIES) == 516 and refs.bits(None, refs.AMENITIES) == 0
    for table in (refs.HOME_TYPES, refs.AMENITIES, refs.FEATURES, refs.SPECIALTIES):
        assert len(set(table.values())) == len(table)
        assert all(code & (code - 1) == 0 for code in table.values())       # one bit each


# ---- listings/search -----------------------------------------------------------------------

def test_search_defaults():
    data = search(location="  Austin,   TX ")
    assert data["location"] == "Austin, TX" and data["company"] is None and data["map_box"] is None
    assert data["sort"] == 0 and data["page"] == 1
    for name in ("min_price", "max_price", "min_beds", "max_beds", "min_baths", "home_types", "pets", "specialty",
                 "amenities", "features", "min_rating", "min_sqft", "max_sqft", "move_in_date", "min_lease_months",
                 "max_lease_months", "keywords"):
        assert data[name] is None, name
    assert search(location="Austin, TX", sort="")["sort"] == 0             # an empty sort is the default


def test_search_takes_a_company_or_a_map_box_instead():
    assert search(company=COMPANY_LINK)["company"] == "9p24s85"
    assert search(company="DV0GTNL")["company"] == "dv0gtnl"
    assert search(map_box="30.25,-97.76,30.29,-97.72")["map_box"] == {
        "south": 30.25, "west": -97.76, "north": 30.29, "east": -97.72}


def test_search_needs_exactly_one_area():
    assert search_error() == {"location": ["Give a location, a company or a map_box."]}
    assert search_error(location="") == {"location": ["Give a location, a company or a map_box."]}
    assert search_error(location="Austin, TX", company="dv0gtnl") == {
        "company": ["Give only one of location, company and map_box (got location, company)."]}
    assert "map_box" in search_error(company="dv0gtnl", map_box="30.25,-97.76,30.29,-97.72")


def test_search_filters_map_to_the_sites_codes():
    data = search(location="Austin, TX", min_price="1000", max_price="2000", min_beds="0", max_beds="2",
                  min_baths="2", home_types="Houses, condos,houses", pets="DOG", specialty="student",
                  amenities="pool, dishwasher", features="new,by_owner", min_rating="4", min_sqft="800",
                  max_sqft="1200", move_in_date=NEXT_MONTH, min_lease_months="6", max_lease_months="12",
                  keywords=" roof   top ", sort="rent_low_to_high", page="3")
    assert (data["min_price"], data["max_price"], data["min_beds"], data["max_beds"], data["min_baths"]) == (
        1000, 2000, 0, 2, 2)
    assert data["home_types"] == [2, 4] and data["pets"] == 1 and data["specialty"] == 4
    assert data["amenities"] == [512, 4] and data["features"] == [2, 8] and data["min_rating"] == 24
    assert (data["min_sqft"], data["max_sqft"], data["move_in_date"]) == (800, 1200, NEXT_MONTH)
    assert (data["min_lease_months"], data["max_lease_months"]) == (6, 12)
    assert data["keywords"] == "roof top" and data["sort"] == 2 and data["page"] == 3


@pytest.mark.parametrize("name", list(refs.SORTS))
def test_search_every_sort(name):
    assert search(location="Austin, TX", sort=name)["sort"] == refs.SORTS[name]


@pytest.mark.parametrize("field, table", [("pets", refs.PETS), ("specialty", refs.SPECIALTIES),
                                          ("min_rating", refs.MIN_RATINGS)])
def test_search_every_choice(field, table):
    for name, code in table.items():
        assert search(location="Austin, TX", **{field: name})[field] == code


@pytest.mark.parametrize("query, field, says", [
    ({"min_beds": "5"}, "min_beds", "from 0 (studio) to 4"),
    ({"min_beds": "-1"}, "min_beds", "from 0 (studio) to 4"),
    ({"max_beds": "4"}, "max_beds", "from 0 (studio) to 3"),              # the site reads 4 as "4+": no bound at all
    ({"min_beds": "two"}, "min_beds", "Not a valid integer"),
    ({"min_baths": "1.5"}, "min_baths", "Not a valid integer"),           # the site answers its default place for 1.5
    ({"min_baths": "4"}, "min_baths", "less than or equal to 3"),
    ({"min_price": "0"}, "min_price", "greater than or equal to 1"),
    ({"min_price": "2000", "max_price": "1000"}, "max_price", "Must not be below min_price"),
    ({"min_beds": "3", "max_beds": "1"}, "max_beds", "Must not be below min_beds"),
    ({"min_sqft": "900", "max_sqft": "500"}, "max_sqft", "Must not be below min_sqft"),
    ({"min_lease_months": "12", "max_lease_months": "6"}, "max_lease_months", "Must not be below min_lease_months"),
    ({"max_lease_months": "25"}, "max_lease_months", "less than or equal to 24"),
    ({"home_types": "houses,castles"}, "home_types", "'castles' is not one of: apartments, houses, condos, townhomes"),
    ({"pets": "horse"}, "pets", "Must be one of: dog, cat, dog_and_cat, any"),
    ({"specialty": "student,senior"}, "specialty", "Must be one of: senior, military"),   # one at a time
    ({"amenities": "pool,helipad"}, "amenities", "'helipad' is not one of"),
    ({"features": "haunted"}, "features", "'haunted' is not one of"),
    ({"min_rating": "3"}, "min_rating", "Must be one of: 4, 5"),
    ({"move_in_date": "02/01/2027"}, "move_in_date", "YYYY-MM-DD"),
    ({"move_in_date": "2020-01-01"}, "move_in_date", "today or a future date"),
    ({"sort": "cheapest"}, "sort", "Must be one of: default, rent_high_to_low"),
    ({"page": "0"}, "page", "greater than or equal to 1"),
    ({"page": "501"}, "page", "less than or equal to 500"),
    ({"keywords": "x" * 101}, "keywords", "100"),
])
def test_search_rejects(query, field, says):
    errors = search_error(location="Austin, TX", **query)
    assert list(errors) == [field] and says in " ".join(errors[field])


def test_search_rejects_a_long_location_a_bad_company_and_an_unknown_param():
    assert "120" in " ".join(search_error(location="x" * 121)["location"])
    assert "management company id" in " ".join(search_error(company="greystar")["company"])
    assert "south,west,north,east" in " ".join(search_error(map_box="1,2,3")["map_box"])
    assert search_error(location="Austin, TX", bedrooms="2") == {"bedrooms": ["Unknown field."]}


def test_error_message_names_the_param():
    data, error = load_query(schemas.ListingsSearchSchema, {"location": "Austin, TX", "min_baths": "1.5"})
    assert data is None
    assert error["error"] == "Invalid parameters: min_baths: Not a valid integer."
    assert error["errors"] == {"min_baths": ["Not a valid integer."]}


# ---- listings/details, reviews, photos -----------------------------------------------------

@pytest.mark.parametrize("schema", [schemas.ListingsDetailsSchema, schemas.ListingsPhotosSchema])
def test_listing_id_is_an_id_or_a_link(schema):
    assert schema().load({"listing_id": "940ms65"}) == {"listing_id": "940ms65"}
    assert schema().load({"listing_id": LISTING_LINK}) == {"listing_id": "940ms65"}
    data, error = load_query(schema, {})
    assert data is None and error["errors"] == {"listing_id": ["Missing data for required field."]}
    data, error = load_query(schema, {"listing_id": "not a listing"})
    assert data is None and "Must be a listing id (940ms65) or an apartments.com listing link" in error["error"]
    data, error = load_query(schema, {"listing_id": "940ms65", "url": LISTING_LINK})
    assert data is None and error["errors"] == {"url": ["Unknown field."]}


def test_reviews_schema():
    assert schemas.ListingsReviewsSchema().load({"listing_id": LISTING_LINK}) == {
        "listing_id": "940ms65", "sort": refs.REVIEW_SORTS["most_recent"], "page": 1}
    for name, code in refs.REVIEW_SORTS.items():
        assert schemas.ListingsReviewsSchema().load({"listing_id": "940ms65", "sort": name})["sort"] == code
    assert schemas.ListingsReviewsSchema().load({"listing_id": "940ms65", "sort": "", "page": "2"}) == {
        "listing_id": "940ms65", "sort": refs.REVIEW_SORTS["most_recent"], "page": 2}
    data, error = load_query(schemas.ListingsReviewsSchema, {"listing_id": "940ms65", "sort": "newest"})
    assert data is None and "sort: Must be one of: most_recent, most_helpful" in error["error"]
    data, error = load_query(schemas.ListingsReviewsSchema, {"listing_id": "940ms65", "page": "0"})
    assert data is None and list(error["errors"]) == ["page"]


def test_every_field_has_a_description():
    for schema in (schemas.ListingsSearchSchema, schemas.ListingsDetailsSchema, schemas.ListingsReviewsSchema,
                   schemas.ListingsPhotosSchema):
        for name, field in schema().fields.items():
            assert field.metadata.get("description"), f"{schema.__name__}.{name}"
