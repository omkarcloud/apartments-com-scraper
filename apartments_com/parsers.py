"""Raw JSON / HTML -> clean dicts for every /apartments-com/* endpoint.
Pure functions, no I/O.

Fixtures (fixtures/, raw answers of www.apartments.com taken 2026-12-03 and
2026-12-04):

  search_*.json     POST /api/listing-search: 40 cards as HTML inside
                    results.placardsHtml, the map pins, counts and paging
  location_*.json   POST /services/geography/smartsearch
  details_*.json    POST /services/property/feeDetail
  card_*.json       POST /api/listing-search/info-card
  reviews_*.json    POST /services/reviews/profile/get
  photos_*.json     POST /services/property/media
  scores_*.json     POST /services/geography/vendorscore

The site's codes are read through the tables below. Each label is the
site's own word for the code, read from a listing page that showed it
next to a detail answer that carried it (2026-12-03 / 04, 123 detail
answers, 20 pages). A code that is not in a table comes back as null.
"""
import json
import re
from urllib.parse import parse_qsl, urlsplit

from bs4 import BeautifulSoup

from apartments_com.refs import COUNTRY_CODES, company_link
from scraper_utils.dates import iso_day, iso_utc
from scraper_utils.links import with_params
from scraper_utils.text import clean, lower_snake, multiline, plain
from scraper_utils.values import amount, as_dict, as_list, g, number, to_int

PAGE_SIZE = 40                  # cards on a full result page
REVIEWS_PAGE_SIZE = 50          # reviews of one page here (the site sends them all at once)

CURRENCIES = {1: "USD", 2: "CAD"}           # MonetaryUnitType / monetaryUnit
COUNTRY_CURRENCIES = {"US": "USD", "CA": "CAD"}

GEOGRAPHY_TYPES = {1: "state", 2: "city", 3: "zip_code", 4: "neighborhood", 5: "property", 7: "map_area",
                   8: "address", 13: "university", 16: "company"}

PROPERTY_TYPES = {1: "apartment_community", 2: "apartment", 3: "house", 5: "townhome", 7: "condo"}
CARD_PROPERTY_TYPES = {"apartment for rent": "apartment", "house for rent": "house", "condo for rent": "condo",
                       "townhome for rent": "townhome", "room for rent": "room"}
CARD_SPECIALTIES = {"student": "student", "senior": "senior", "incomerestriction": "income_restricted"}

PARKING_TYPES = {1: "Surface Lot", 3: "Covered", 4: "Street Parking", 5: "Garage Lot", 7: "Other", 8: "Carport",
                 10: "Electric Vehicle Parking", 11: "Garage - Attached", 12: "Garage - Detached", 16: "Parking"}
STORAGE_TYPES = {1: "Bike Rack", 2: "Bike Storage", 3: "Storage Locker", 4: "Storage Unit", 6: "Storage - Medium"}
PET_TYPES = {1: "dogs", 2: "cats", 3: "birds", 4: "fish", 5: "reptiles", 6: "other"}
PET_POLICIES = {1: "negotiable", 2: "no_pets_allowed"}      # PetTolerance
PET_INTERVIEW, PET_SPAYED = 2, 4                            # bits of PetRequirements
WEIGHT_IN_POUNDS = 1                                        # WeightUnit
UTILITIES = {1: "Gas", 2: "Water", 3: "Electricity", 4: "Heat", 5: "Trash Removal", 6: "Sewer", 7: "Cable",
             8: "Air Conditioning", 9: "Internet"}
LEED = {2: "LEED Certified", 5: "LEED Silver"}              # LeedType (1 = none)
AVAILABILITY = {1: "available", 2: "not_available", 3: "available_soon"}
SPECIALTY_BITS = {1: "senior", 4: "student", 8: "corporate", 16: "short_term", 32: "income_restricted"}
RENTAL_PLAN, RENTAL_UNIT = 1, 2                             # RentalType
DAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")   # OfficeHours.Day
FEE_FREQUENCIES = {1: "one_time", 5: "monthly", 7: "yearly", 9: "per_occurrence"}
FEE_DUE = {10: "application", 20: "move_in"}                # FeeDueAtId
FEE_SECTIONS = (("OneTimeBasics", "one_time"), ("UtilitiesAndEssentials", "utilities_and_essentials"),
                ("Pets", "pets"), ("Parking", "parking"), ("Storage", "storage"), ("AddOns", "add_ons"),
                ("Situational", "situational"))
SCHOOL_GRADES = ("PK", "K", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12")      # bits of Grades
SCHOOL_LEVELS = (("ElementarySchools", "elementary"), ("MiddleSchools", "middle"), ("HighSchools", "high"))
SCORE_TYPES = {"Walkability": "walk", "Transit": "transit", "Drivability": "drive", "Bikeability": "bike"}
MONTHS = {name: i for i, name in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                             "dec"), 1)}
TRACKING_PARAMS = ("utm_source", "utm_medium", "utm_campaign", "utm_id", "utm_content", "utm_term", "rcstdid")

_MONEY_RE = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_CITY_LINE_RE = re.compile(r"^(?P<city>.+?),\s*(?P<state>[A-Z]{2})(?:\s+(?P<postal>[A-Z0-9][A-Z0-9 -]{2,9}))?$")
_STYLE_URL_RE = re.compile(r"url\(\s*['\"]?([^'\")]+)")
_UNIT_TITLE_RE = re.compile(r"^\s*Unit\s+(.+?)\s+at\s+\S", re.I)
_LEASE_RE = re.compile(r"(\d+)\s*Month", re.I)


# ---- small readers ---------------------------------------------------------------------

def text_or_none(value):
    """A trimmed, whitespace-collapsed text; None for '' and non-strings."""
    return clean(value) if isinstance(value, str) else None


def note(value):
    """A free-text note as plain text; None for empty and for the site's
    own "None" / "N/A"."""
    text = multiline(plain(value)) if isinstance(value, str) else None
    return None if not text or text.strip().lower() in ("none", "n/a", "na") else text


def month(value):
    """'Jan 2016' -> '2016-01' (None for anything else)."""
    found = re.fullmatch(r"([A-Za-z]{3})[a-z]*\.? (\d{4})", clean(value) or "") if isinstance(value, str) else None
    number_ = MONTHS.get(found.group(1).lower()) if found else None
    return f"{found.group(2)}-{number_:02d}" if number_ else None


def flag(value):
    return value if isinstance(value, bool) else None


def positive(value):
    """A number above zero (whole numbers as int); 0, None and junk -> None."""
    n = number(value)
    return n if n else None


def money(value):
    """A money amount, 0 included; None for None and junk."""
    return amount(value)


def phone(value):
    """Ten digits as the site prints a phone, '(864) 528-1774'; anything
    else as written; None for empty."""
    text = text_or_none(str(value)) if value is not None else None
    if not text:
        return None
    digits = re.sub(r"\D", "", text)
    if len(digits) == 10 and len(text) <= 14:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return text


def without_tracking(link):
    """A link without the campaign params the site adds to it (every `utm_*`
    one too: utm_knock=a on a leasing site's link); None for empty."""
    link = text_or_none(link)
    if not link:
        return None
    names = set(TRACKING_PARAMS) | {name for name, _ in parse_qsl(urlsplit(link).query, keep_blank_values=True)
                                    if name.lower().startswith("utm_")}
    return with_params(link, **{name: None for name in names}).rstrip("?")


def currency(code, country=None):
    return CURRENCIES.get(code) or COUNTRY_CURRENCIES.get(country or "")


def money_range(text):
    """Every dollar amount in a text, as numbers ('$1,098 - $2,438' -> [1098, 2438])."""
    return [number(m.replace(",", "")) for m in _MONEY_RE.findall(text or "")]


def count_range(text):
    """'Studio - 3 bd' -> (0, 3); '1 - 2 ba' -> (1, 2); '1.5 ba' -> (1.5, 1.5); no number -> (None, None)."""
    text = text or ""
    values = [number(n) for n in _NUMBER_RE.findall(text)]
    if "studio" in text.lower():
        values.insert(0, 0)
    if not values:
        return None, None
    return values[0], values[-1]


def lease_months(text):
    found = _LEASE_RE.search(text or "")
    return int(found.group(1)) if found else None


def clock(value):
    """'0001-01-01T13:00:00+00:00' -> '13:00' (the site keeps a clock time in a date)."""
    found = re.search(r"T(\d{2}:\d{2})", value or "")
    return found.group(1) if found else None


def split_city_line(text):
    """'Austin, TX 78726' -> ('Austin', 'TX', '78726'); 'Toronto, ON M5A 1B5' too."""
    found = _CITY_LINE_RE.match(clean(text) or "")
    if not found:
        return None, None, None
    return found.group("city"), found.group("state"), found.group("postal")


def set_bits(value, table):
    """The names of the bits of `value` that `table` knows."""
    value = to_int(value) or 0
    return [name for bit, name in table.items() if value & bit]


# ---- locations ---------------------------------------------------------------------------

def parse_location(criteria):
    """The place the site's search box read from free text -> {"geography":
    the site's own object (sent back to its search), "country": US / CA},
    or None when the text named no place."""
    criteria = as_dict(criteria)
    geography = as_dict(criteria.get("Geography"))
    if criteria.get("SmartSearchParsedStatus") != 2 or not geography.get("ID"):
        return None
    country = COUNTRY_CODES.get(g(geography, "Address", "CountryCode", default="") or "", "US")
    return {"geography": geography, "country": country}


def _location(payload):
    """The place a search answer is for."""
    shown = as_dict(g(payload, "map", "geography", default=None))
    sent = as_dict(g(payload, "lastSearchCriteria", "Geography", default=None))
    address = as_dict(sent.get("Address"))
    bounds = as_dict(shown.get("geographyBounds"))
    code = shown.get("geographyType") or sent.get("GeographyType")
    return {
        "id": text_or_none(shown.get("geographyId") or sent.get("ID")),
        "name": text_or_none(shown.get("geographyDisplay") or sent.get("Display")),
        "type": GEOGRAPHY_TYPES.get(code),
        "city": text_or_none(address.get("City")),
        "state": text_or_none(address.get("State")),
        "county": text_or_none(address.get("County")),
        "postal_code": text_or_none(address.get("PostalCode")),
        "country": COUNTRY_CODES.get(address.get("CountryCode") or g(payload, "lastSearchCriteria", "Map",
                                                                    "CountryCode", default="") or ""),
        "latitude": number(g(sent, "Location", "Latitude", default=None)),
        "longitude": number(g(sent, "Location", "Longitude", default=None)),
        "bounds": {k: number(bounds.get(k)) for k in ("south", "west", "north", "east")} if bounds else None,
    }


# ---- search ------------------------------------------------------------------------------

def _schema_items(payload):
    """{listing id: the schema.org item the answer carries for it}. The
    answer of a map-box, company or empty search carries none."""
    try:
        graph = json.loads(g(payload, "seo", "structuredSchema", default="") or "{}").get("@graph")
    except (ValueError, AttributeError):
        return {}
    items = {}
    for node in as_list(graph):
        for element in as_list(g(node, "mainEntity", "itemListElement", default=None)):
            item = as_dict(as_dict(element).get("item"))
            found = re.search(r"/([a-z0-9]{7})/?(?:[#?].*)?$", item.get("url") or "")
            if found:
                items[found.group(1)] = item
    return items


def _text(node):
    return clean(node.get_text(" ", strip=True)) if node is not None else None


def _first(card, selector):
    return card.select_one(selector)


def _card_bed_rents(card):
    """The card's price per bedroom count: [{"beds", "rent", "is_starting_price"}].
    A single home's box reads "3 Beds, 2 Baths, 1,200 sq ft": its bedroom
    count is the first part."""
    rows = []
    for box in card.select(".bedRentBox"):
        beds, price = _text(_first(box, ".bedTextBox")), _text(_first(box, ".priceTextBox"))
        amounts = money_range(price)
        if beds and amounts:
            rows.append({"beds": beds.split(",")[0].rstrip(" +").strip(), "rent": amounts[0],
                         "is_starting_price": bool(price and price.rstrip().endswith("+"))})
    return rows


def _card_base_rents(card):
    """The base rents and the note behind a card's "Total Monthly Price"."""
    holder = _first(card, "[data-total-monthly-price-tooltip]")
    try:
        tip = json.loads(holder["data-total-monthly-price-tooltip"]) if holder is not None else {}
    except (ValueError, KeyError):
        tip = {}
    rows = []
    for row in as_list(g(tip, "baseRent", "rows", default=None)):
        amounts = money_range(as_dict(row).get("rent"))
        if amounts:
            rows.append({"beds": text_or_none(row.get("beds")), "rent": amounts[0],
                         "is_starting_price": bool(row.get("plus"))})
    return rows, text_or_none(tip.get("detail"))


def _card_company(card):
    logo = _first(card, ".property-logo")
    name = text_or_none(logo.get("aria-label")) if logo is not None else None
    image = _STYLE_URL_RE.search(logo.get("style") or "") if logo is not None else None
    key = text_or_none(card.get("data-ck"))
    if not (key or name):
        return None
    return {"id": key, "name": name, "link": company_link(key, name), "logo": image.group(1) if image else None}


def parse_card(card, pin=None, schema=None, nearby=False):
    """One search card (a bs4 <article>) -> a listing row. `pin` is its map
    pin, `schema` its schema.org item, where the answer carries them;
    `nearby` says the card stands under the site's "More Rentals Near
    <place>" heading (outside the place searched)."""
    pin, schema = as_dict(pin), as_dict(schema)
    more = _first(card, "[data-listing-more]")
    data = more.attrs if more is not None else {}
    try:
        share = json.loads(data.get("data-listing-share-lines") or "[]")
    except ValueError:
        share = []
    share = [s if isinstance(s, str) else "" for s in share] + [""] * 9
    country = text_or_none(card.get("data-countrycode"))
    street = text_or_none(share[2]) or text_or_none(g(schema, "mainEntity", "address", "streetAddress", default=None))
    city, state, postal = split_city_line(share[3])
    price_line = share[7]
    is_total = price_line.startswith("Total Monthly Price")
    prices = money_range(price_line)
    beds_min, beds_max = count_range(share[5])
    baths_min, baths_max = count_range(share[6])
    size = re.search(r"([\d,]+)\s*sq\s*ft", _text(_first(card, ".bedTextBox, .bed-range, .property-beds")) or "", re.I)
    base_rents, fees_note = _card_base_rents(card)
    link = text_or_none(data.get("data-listing-url"))
    video = _first(card, "a.videos")
    kind = (_text(_first(card, ".property-type-for-rent")) or "").lower()
    agent = " ".join(filter(None, (_text(_first(card, ".first-name")), _text(_first(card, ".last-name"))))) or None
    building = _first(card, "a.js-building-propertypurl")
    dial = _first(card, "[phone-data]")
    rent_min, rent_max = positive(pin.get("minRent")), positive(pin.get("maxRent"))
    if not is_total and prices:
        # the card prints the base rent itself. A Canadian pin carries the same rent cut down to
        # the dollar where the card rounds it ("$1,499 - $2,999" beside a pin of 1498 / 2998)
        rent_min, rent_max = prices[0], prices[-1]
    name = text_or_none(data.get("data-listing-name"))
    unit = None
    if "featured-unit" in (card.get("class") or []):
        # one unit of a listing in a card of its own ("Unit 2505 at The Residences at ATX
        # Tower"), beside the listing's own card with the same id: its rent is the unit's
        # (the card's base rent), while the pin carries the whole listing's range
        title = _UNIT_TITLE_RE.match(name or "")
        unit = title.group(1) if title else name
        if is_total:
            rent_min = rent_max = base_rents[0]["rent"] if len(base_rents) == 1 else None
    amenities = _text(_first(card, ".property-amenities"))
    specialties = [CARD_SPECIALTIES[s.strip().lower()] for s in (card.get("data-specialty") or "").split(",")
                   if s.strip().lower() in CARD_SPECIALTIES]
    return {
        "id": text_or_none(card.get("data-listingid")),
        "link": link.split("#")[0] if link else None,
        "name": name,
        "unit": unit,
        "is_nearby": nearby,
        "property_type": CARD_PROPERTY_TYPES.get(kind) or ("apartment_community" if card.get("data-ck") else None),
        "address": {
            "street": street,
            "city": city or text_or_none(g(schema, "mainEntity", "address", "addressLocality", default=None)),
            "state": state or text_or_none(g(schema, "mainEntity", "address", "addressRegion", default=None)),
            "postal_code": postal or text_or_none(g(schema, "mainEntity", "address", "postalCode", default=None)),
            "country": country,
            "full": text_or_none(data.get("data-listing-address")),
        },
        "latitude": number(pin.get("latitude")) or number(g(schema, "mainEntity", "geo", "latitude", default=None)),
        "longitude": number(pin.get("longitude")) or number(g(schema, "mainEntity", "geo", "longitude", default=None)),
        "phone": phone(dial.get("phone-data")) if dial is not None else phone(schema.get("telephone")),
        "rent_min": rent_min,
        "rent_max": rent_max,
        "total_monthly_price_min": prices[0] if is_total and prices else None,
        "total_monthly_price_max": prices[-1] if is_total and prices else None,
        "currency": currency(pin.get("monetaryUnit"), country),
        "beds_min": beds_min,
        "beds_max": beds_max,
        "baths_min": baths_min,
        "baths_max": baths_max,
        "sqft": to_int(size.group(1).replace(",", "")) if size else None,
        "rents_by_beds": _card_bed_rents(card),
        "base_rents_by_beds": base_rents,
        "monthly_fees_note": fees_note,
        "lease_months": lease_months(share[8]) or lease_months(_text(_first(card, ".lease-term-month"))),
        "special_offer": _text(_first(card, ".specials-badge")),
        "amenities": [a.strip() for a in amenities.split(",") if a.strip()] if amenities else [],
        "specialties": specialties,
        "image": text_or_none(data.get("data-listing-photo")),
        "has_video": card.get("data-has-video") == "true",
        "has_virtual_tour": card.get("data-has-virtual-tour") == "true",
        "video_link": text_or_none(video.get("data-video-url")) if video is not None else None,
        "has_online_application": _first(card, ".js-applyNow") is not None,
        "management_company": _card_company(card),
        "is_for_rent_by_owner": _first(card, ".forrentbyownerStoryIcon") is not None,
        "listed_by": agent,
        "building": ({"name": _text(building), "link": text_or_none(building.get("href"))}
                     if building is not None else None),
        "year_built": to_int(_text(_first(card, ".yearBuiltTextBox.value"))),
        "units_available": to_int(_text(_first(card, ".unitTextBox.value"))),
        "stories_count": to_int(_text(_first(card, ".storyTextBox.value"))),
    }


def _market_snapshot(soup):
    """The "Austin Market Snapshot" box some result pages carry among their
    cards: the market's average rent and its change in a year."""
    box = soup.select_one("section.marketSnapshot")
    if box is None:
        return None
    text = _text(box) or ""
    title = _text(box.select_one("p.title"))
    average = re.search(r"Average (.+?) Rent is \$\s*([\d,]+)", text)
    change = re.search(r"\b(Up|Down) -?(\d+(?:\.\d+)?)%", text)
    link = box.select_one("a[href]")
    if not average:
        return None
    return {
        "market": re.sub(r"\s*Market Snapshot$", "", title or "") or None,
        "average_rent": number(average.group(2).replace(",", "")),
        "average_rent_of": average.group(1),
        "yearly_change_percent": (number(change.group(2)) * (1 if change.group(1) == "Up" else -1)) if change else None,
        "link": text_or_none(link.get("href")) if link is not None else None,
    }


SEARCH_BOX_PARAMS = ("ss", "ssps")


def _search_link(payload):
    """The site's own address of this search: place, filters, sort and page.

    `urlState.self` carries them all; `seo.canonical` is the place's page with
    the filters dropped, and empty for a company or a map box. A search made
    through the site's search box also carries what was typed there (`ss`,
    `ssps`), which is not part of the search.
    """
    link = text_or_none(g(payload, "urlState", "self", default=None))
    if not link:
        return text_or_none(g(payload, "seo", "canonical", default=None))
    return with_params(link, **{name: None for name in SEARCH_BOX_PARAMS}).rstrip("?")


def parse_search(payload, page=1):
    """One answer of the search call -> the page of listings with its place,
    counts and `pagination`. The site answers a page past the end with its
    last page: that is an empty page here."""
    results = as_dict(payload.get("results"))
    paging = as_dict(payload.get("paging"))
    area = as_dict(payload.get("map"))
    answered_page = to_int(paging.get("page")) or 1
    has_results = bool(results.get("hasResults"))
    total_pages = to_int(paging.get("totalPages")) or (1 if has_results else 0)
    rows, snapshot = [], None
    if has_results and page <= answered_page:
        pins = {p.get("listingKey"): p for p in as_list(area.get("pins")) if isinstance(p, dict)}
        schema = _schema_items(payload)
        soup = BeautifulSoup(results.get("placardsHtml") or "", "lxml")
        snapshot = _market_snapshot(soup)
        # when few listings match, the site adds rentals from around the place under a
        # heading of its own ("More Rentals Near Palo Alto, CA: We found 25 more rentals
        # that closely match your search"); they count in the total
        heading = soup.select_one("section.expandedListing")
        for card in soup.select("article[data-listingid]"):
            key = card.get("data-listingid")
            nearby = heading is not None and card.find_previous("section", class_="expandedListing") is not None
            rows.append(parse_card(card, pins.get(key), schema.get(key), nearby))
    total = to_int(area.get("listingCount"))
    return {
        "location": _location(payload),
        "link": _search_link(payload),
        "title": text_or_none(g(payload, "breadcrumbs", "h1", default=None)),
        "listings_count": total or 0,
        "units_count": to_int(results.get("availabilityCount")) or 0,
        "new_listings_count": to_int(area.get("newListingCount")) or 0,
        "market_snapshot": snapshot,
        "listings": rows,
        "pagination": {"page": page, "items_per_page": PAGE_SIZE, "total_pages": total_pages,
                       "total_count": total or 0},
    }


def search_geography_id(payload):
    """The id of the place a search answer is for (None for a map box)."""
    return text_or_none(g(payload, "map", "geography", "geographyId", default=None))


# ---- the listing card --------------------------------------------------------------------

def parse_listing_card(payload):
    """The info-card answer -> what the other endpoints take from it."""
    payload = as_dict(payload)
    return {
        "id": text_or_none(payload.get("listingKey")),
        "link": text_or_none(payload.get("propertyUrl")),
        "name": text_or_none(payload.get("propertyName")),
        "address": text_or_none(payload.get("address")),
        "image": text_or_none(payload.get("photoUrl")),
        "special_offer": text_or_none(payload.get("specialOfferBadge")),
        "has_video": flag(payload.get("hasVideo")),
        "has_3d_tour": flag(payload.get("has3dTour")),
    }


# ---- details -----------------------------------------------------------------------------

def _address(raw):
    raw = as_dict(raw)
    street, unit = text_or_none(raw.get("DeliveryAddress")), text_or_none(raw.get("UnitNumber"))
    city, state, postal = (text_or_none(raw.get(k)) for k in ("City", "State", "PostalCode"))
    line = ", ".join(filter(None, (" ".join(filter(None, (street, f"Unit {unit}" if unit else None))) or None, city,
                                   " ".join(filter(None, (state, postal))) or None)))
    return {
        "street": street,
        "unit": unit,
        "city": city,
        "state": state,
        "postal_code": postal,
        "country": text_or_none(raw.get("Country")),
        "county": text_or_none(raw.get("County")),
        "full": line or None,
    }


def _office_hours(rows):
    hours = []
    for row in as_list(rows):
        day = to_int(as_dict(row).get("Day"))
        if day is None or not 0 <= day < len(DAYS):
            continue
        closed = bool(row.get("IsClosed"))
        by_appointment = bool(row.get("IsByAppointment"))
        open_ = not (closed or by_appointment)
        hours.append({"day": DAYS[day], "opens": clock(row.get("TimeOpen")) if open_ else None,
                      "closes": clock(row.get("TimeClose")) if open_ else None, "is_closed": closed,
                      "is_by_appointment": by_appointment})
    hours.sort(key=lambda h: (DAYS.index(h["day"]) - 1) % 7)       # Monday first, as the page lists them
    return hours


def _amenity_groups(categories):
    """[{category, group, items}] for every group that has items."""
    groups = []
    for category in as_list(categories):
        for sub in as_list(as_dict(category).get("SubCategories")):
            items = [n for n in (text_or_none(as_dict(a).get("Name")) for a in as_list(as_dict(sub).get("Amenities"))) if n]
            if items:
                groups.append({"category": text_or_none(category.get("Name")), "group": text_or_none(sub.get("Name")),
                               "items": items})
    return groups


def _rental_amenities(raw):
    names = []
    for sub in as_list(as_dict(raw).get("SubCategories")):
        for item in as_list(as_dict(sub).get("Amenities")):
            name = text_or_none(as_dict(item).get("Name"))
            if name and name not in names:
                names.append(name)
    return names


def _special_offer(raw, badge=None):
    """A rent special of a listing or of one of its rentals; None without one."""
    title, text = text_or_none(raw.get("RentSpecialsTitle")), multiline(raw.get("RentSpecials"))
    category = text_or_none(raw.get("RentSpecialCategoryDesc"))
    if not (title or text or category or badge):
        return None
    return {"label": badge or category, "title": title, "text": text, "terms": note(raw.get("RentSpecialTerms")),
            "expires_on": iso_day(raw.get("RentSpecialsExpiration"))}


def _rental(raw):
    """What a floor plan and a unit have in common."""
    return {
        "name": text_or_none(raw.get("Name")),
        "beds": number(raw.get("Beds")),
        "baths": number(raw.get("Baths")),
        "rent_min": positive(raw.get("Rent")),
        "rent_max": positive(raw.get("MaxRent")),
        "total_monthly_price_min": positive(raw.get("MinTotalMonthlyPrice")),
        "total_monthly_price_max": positive(raw.get("MaxTotalMonthlyPrice")),
        "deposit": positive(raw.get("Deposit")),
        "sqft_min": positive(raw.get("SquareFeet")),
        "sqft_max": positive(raw.get("MaxSquareFeet")),
        "availability": AVAILABILITY.get(raw.get("AvailabilityStatus")),
        "available_on": iso_day(raw.get("AvailableDate")),
        "lease_months": positive(raw.get("StandardLeaseTerm")),
        "lease_months_min": positive(raw.get("MinLeaseTerm")),
        "lease_months_max": positive(raw.get("MaxLeaseTerm")),
        "is_new": flag(raw.get("IsNew")),
        "is_featured": flag(raw.get("IsFeatured")),
        "description": multiline(raw.get("Description")),
        "amenities": _rental_amenities(raw.get("InteriorAmenities")),
        "special_offer": _special_offer(raw),
    }


def _unit(raw):
    row = _rental(raw)
    return {"id": text_or_none(raw.get("UnitKey")), "number": text_or_none(raw.get("UnitNumber")),
            **{k: v for k, v in row.items() if k != "name"},
            "apply_link": without_tracking(raw.get("ApplyNowUrl"))}


def _floor_plans(rentals):
    """The site's flat list of floor plans (RentalType 1) and units (2) ->
    each plan with its units. A unit whose plan is not listed (a single
    home, a unit of a building) gets a plan of its own."""
    plans, by_key = [], {}
    rentals = [r for r in as_list(rentals) if isinstance(r, dict)]
    for raw in rentals:
        if raw.get("RentalType") != RENTAL_PLAN:
            continue
        plan = {"id": text_or_none(raw.get("ModelKey")), **_rental(raw),
                "units_available": to_int(raw.get("EstimatedUnitsAvailable")),
                "units_count": to_int(raw.get("UnitCount")), "units": []}
        plans.append(plan)
        if plan["id"]:
            by_key[plan["id"]] = plan
    for raw in rentals:
        if raw.get("RentalType") != RENTAL_UNIT:
            continue
        plan = by_key.get(text_or_none(raw.get("ModelKey")))
        if plan is None:
            plan = {"id": text_or_none(raw.get("ModelKey")), **_rental(raw), "units_available": None,
                    "units_count": None, "units": []}
            plans.append(plan)
            if plan["id"]:
                by_key[plan["id"]] = plan
        plan["units"].append(_unit(raw))
    return plans


def _spread(plans, low, high=None):
    values = [p[k] for p in plans for k in (low, high or low) if p.get(k) is not None]
    return (min(values), max(values)) if values else (None, None)


def _fee(raw):
    kind = raw.get("FeeAmountTypeId")
    return {
        "name": text_or_none(raw.get("FeeDisplayName")),
        "applies_to": text_or_none(raw.get("Description")),
        "amount": money(raw.get("FeeAmount")) if raw.get("FeeAmount") is not None else None,
        "amount_min": money(raw.get("FeeAmountMin")) if raw.get("FeeAmountMin") is not None else None,
        "amount_max": money(raw.get("FeeAmountMax")) if raw.get("FeeAmountMax") is not None else None,
        "percent_of_rent": number(raw.get("FeeModifierPct")) if kind == 4 else None,
        "amount_text": text_or_none(raw.get("Value")),
        "frequency": FEE_FREQUENCIES.get(raw.get("FeeFrequencyId")),
        "due_at": FEE_DUE.get(raw.get("FeeDueAtId")),
        "is_required": bool(raw.get("IsFeeRequiredFlag")),
        "is_refundable": bool(raw.get("IsFeeRefundableFlag")),
        "is_paid_to_third_party": bool(raw.get("IsFeePaidToThirdParty")),
        "max_count": positive(raw.get("MaxUnitsAllowed")),
        "weight_limit_lbs": positive(raw.get("Weight")),
        "comments": note(raw.get("Comments")),
        "restrictions": note(raw.get("Restrictions")),
        "disclaimer": text_or_none(raw.get("Disclaimer")),
    }


def _fees(table):
    table = as_dict(table)
    fees = {name: [_fee(row) for row in as_list(table.get(key)) if isinstance(row, dict)]
            for key, name in FEE_SECTIONS}
    footer = as_dict(table.get("Footer"))
    fees["disclaimer"] = text_or_none(footer.get("PropertyFeeDisclaimerContent"))
    return fees


def _pet_policies(rows):
    policies = []
    for raw in as_list(rows):
        raw = as_dict(raw)
        needs = to_int(raw.get("PetRequirements")) or 0
        in_pounds = raw.get("WeightUnit") == WEIGHT_IN_POUNDS
        policies.append({
            "pet": PET_TYPES.get(raw.get("PetType")),
            "fee_min": money(raw.get("MinFee")) if raw.get("MinFee") is not None else None,
            "fee_max": money(raw.get("MaxFee")) if raw.get("MaxFee") is not None else None,
            "deposit": money(raw.get("Deposit")) if raw.get("Deposit") is not None else None,
            "monthly_rent": money(raw.get("MonthlyRent")) if raw.get("MonthlyRent") is not None else None,
            "max_pets": positive(raw.get("MaxNumOfPets")),
            "weight_limit_lbs": positive(raw.get("MaxWeight")) if in_pounds else None,
            "is_interview_required": bool(raw.get("IsPetInterviewRequired") or needs & PET_INTERVIEW),
            "is_spay_or_neuter_required": bool(raw.get("IsSpayedOrNeuteredRequired") or needs & PET_SPAYED),
            "is_declawing_required": bool(raw.get("IsDeclawedRequired")),
            "restrictions": note(raw.get("Restrictions")),
            "comments": note(raw.get("Comments")),
        })
    return policies


def _parking(rows):
    return [{"type": PARKING_TYPES.get(raw.get("ParkingType")), "is_assigned": bool(raw.get("IsAssigned")),
             "spaces_count": positive(raw.get("NumSpaces")), "rent_min": positive(raw.get("ParkingRentMin")),
             "rent_max": positive(raw.get("ParkingRentMax")), "comments": note(raw.get("Comments"))}
            for raw in as_list(rows) if isinstance(raw, dict)]


def _storage(rows):
    return [{"type": STORAGE_TYPES.get(raw.get("StorageType")), "rent": positive(raw.get("Rent")),
             "deposit": positive(raw.get("Deposit")), "comments": note(raw.get("Comments"))}
            for raw in as_list(rows) if isinstance(raw, dict)]


def school_grades(bits):
    """The site's grade bits -> 'PK-5', '6-8', '9-12', 'K' (None for none)."""
    bits = to_int(bits) or 0
    held = [name for i, name in enumerate(SCHOOL_GRADES) if bits & (1 << i)]
    if not held:
        return None
    return held[0] if len(held) == 1 else f"{held[0]}-{held[-1]}"


def _schools(raw):
    schools = []
    for key, kind in (("PublicSchools", "public"), ("PrivateSchools", "private")):
        for level_key, level in SCHOOL_LEVELS:
            for row in as_list(g(raw, key, level_key, default=None)):
                row = as_dict(row)
                schools.append({
                    "name": text_or_none(row.get("Name")),
                    "type": kind,
                    "level": level,
                    "grades": school_grades(row.get("Grades")),
                    "students_count": positive(row.get("Enrollment")),
                    "rating": positive(row.get("Rating")),
                    "district": text_or_none(row.get("DistrictName")),
                    "is_attendance_zone": bool(row.get("IsAssigned")),
                    "address": text_or_none(row.get("StreetAddress")),
                    "city": text_or_none(row.get("City")),
                    "state": text_or_none(row.get("State")),
                    "latitude": number(g(row, "Location", "Latitude", default=None)),
                    "longitude": number(g(row, "Location", "Longitude", default=None)),
                    "link": text_or_none(row.get("OverviewUri")),
                })
    return schools


def _company(raw):
    raw = as_dict(raw)
    key, name = text_or_none(raw.get("CompanyKey")), text_or_none(raw.get("CompanyName"))
    if not (key or name):
        return None
    return {"id": key, "name": name, "link": company_link(key, name),
            "logo": text_or_none(g(raw, "Logo", "Uri", default=None))}


def _agent(raw, company):
    """The person a home is listed by: the agent record, else the contact
    name of the management block. The site fills that name with the
    company's own name cut in two ("Respace" + "LLC") when the listing has
    no person: that is no agent."""
    raw, company = as_dict(raw), as_dict(company)
    first = text_or_none(raw.get("AgentFirstName")) or text_or_none(company.get("AgentFirstName"))
    last = text_or_none(raw.get("AgentLastName")) or text_or_none(company.get("AgentLastName"))
    name = " ".join(filter(None, (first, last)))
    if not raw.get("AgentKey") and (not name or name.lower() == (text_or_none(company.get("CompanyName")) or "").lower()):
        return None
    return {
        "id": text_or_none(raw.get("AgentKey")),
        "name": " ".join(filter(None, (first, last))) or None,
        "first_name": first,
        "last_name": last,
        "link": text_or_none(raw.get("HomesAgentUrl")),
        "photo": text_or_none(g(raw, "AgentPhoto", "Uri", default=None)),
        "bio": multiline(raw.get("AgentBio")),
    }


def _income_limits(rows):
    return [{"persons": to_int(row.get("Persons")), "annual_income": (money_range(row.get("AnnualIncome")) or [None])[0]}
            for row in as_list(rows) if isinstance(row, dict)]


def parse_home_facts(raw):
    """The agent-feed facts of a home: [{"name", "value"}], the site's own
    fact names in snake_case. Not printed on the listing page."""
    facts = []
    for sentence in as_list(as_dict(raw).get("Sentences")):
        sentence = as_dict(sentence)
        name = lower_snake(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", sentence.get("Id") or ""))
        if not name:
            continue
        values = []
        for token in as_dict(sentence.get("Tokens")).values():
            value = g(token, "NumericToken", "Value", default=None)
            if value is None:
                value = text_or_none(g(token, "StringToken", "Value", default=None))
            if value is not None:
                values.append(number(value) if isinstance(value, (int, float)) else value)
        facts.append({"name": name, "value": values[0] if len(values) == 1 else (values or None)})
    return facts


def parse_details(payload, card=None, unshown=False):
    """The detail answer -> a listing in full, or None when the answer has
    no listing in it (an unknown id). `card` is the parsed listing card
    (parse_listing_card): the link, the first photo and the offer badge.

    `renter_rating` is the site's whole-star rounding of the renters'
    average; api.py replaces it with the average itself and fills
    `reviews_count` from the reviews call. `unshown` adds what the site
    carries and prints nowhere on the listing page (the building's own
    grade, the blended grade, a house's agent-feed facts)."""
    raw = as_dict(as_dict(payload).get("ListingDetail"))
    if not raw.get("ListingKey"):
        return None
    card = as_dict(card)
    info = as_dict(raw.get("PropertyInformation"))
    contact = as_dict(raw.get("Contact"))
    address = _address(raw.get("Address"))
    plans = _floor_plans(raw.get("Rentals"))
    units = [u for p in plans for u in p["units"]]
    rent_min, rent_max = _spread(plans, "rent_min", "rent_max")
    beds_min, beds_max = _spread(plans, "beds")
    baths_min, baths_max = _spread(plans, "baths")
    sqft_min, sqft_max = _spread(plans, "sqft_min", "sqft_max")
    name = text_or_none(raw.get("Name"))
    phones = [p for p in (phone(as_dict(p).get("PhoneNumber")) for p in as_list(raw.get("Phones"))) if p]
    leasing_office = as_dict(raw.get("LeasingOfficeAddress"))
    details = {
        "id": text_or_none(raw.get("ListingKey")),
        "link": card.get("link"),
        "name": name or " ".join(filter(None, (address["street"], f"Unit {address['unit']}" if address["unit"] else None))) or None,
        "property_type": PROPERTY_TYPES.get(raw.get("PropertyType")),
        "is_room_for_rent": bool(raw.get("IsRentByRoom")),
        "description": multiline(plain(raw.get("Description"))),
        "image": card.get("image"),
        "has_video": card.get("has_video"),
        "has_3d_tour": card.get("has_3d_tour"),
        "address": {**address,
                    "neighborhood": text_or_none(g(raw, "Neighborhood", "Name", default=None)),
                    "market": text_or_none(g(raw, "Address", "MarketName", default=None))},
        "latitude": number(g(raw, "Address", "Location", "Latitude", default=None)),
        "longitude": number(g(raw, "Address", "Location", "Longitude", default=None)),
        "phone": phones[0] if phones else None,
        "website": without_tracking(contact.get("Url")) or without_tracking(raw.get("ListHubListingUri")),
        "apply_link": without_tracking(raw.get("ApplyNowUri")),
        "languages": [text for text in (text_or_none(code) for code in as_list(raw.get("LanguagesSpoken"))) if text],
        "office_hours": _office_hours(contact.get("OfficeHours")),
        "leasing_office_address": _address(leasing_office)["full"] if leasing_office else None,
        "rent_min": rent_min,
        "rent_max": rent_max,
        "total_monthly_price_min": positive(raw.get("MinTotalMonthlyPrice")),
        "total_monthly_price_max": positive(raw.get("MaxTotalMonthlyPrice")),
        # the site sends these sums with float noise (33.11999989): cents, as it prints them
        "required_monthly_fees_min": amount(raw.get("TotalPropertyFeeMin")) or None,
        "required_monthly_fees_max": amount(raw.get("TotalPropertyFeeMax")) or None,
        "currency": currency(raw.get("MonetaryUnitType"), address["country"]),
        "beds_min": beds_min,
        "beds_max": beds_max,
        "baths_min": baths_min,
        "baths_max": baths_max,
        "sqft_min": sqft_min,
        "sqft_max": sqft_max,
        "lease_terms": text_or_none(raw.get("LeaseTermDisplay")),
        "special_offer": _special_offer(raw, card.get("special_offer")),
        "renter_rating": positive(g(raw, "Rating", "CommunityRating", default=None)),
        "reviews_count": None if g(raw, "Rating", "CommunityRating", default=None) else 0,
        "scores": None,
        "year_built": to_int(info.get("YearBuilt")),
        "last_renovated": month(info.get("LastRenovatedDate")),
        "units_count": positive(info.get("NumberOfUnits")),
        "stories_count": positive(info.get("NumberOfStories")),
        "leed_certification": LEED.get(info.get("LeedType")),
        "is_new_construction": bool(raw.get("IsNewConstruct")),
        "is_furnished": bool(info.get("IsFurnised")),
        "is_for_rent_by_owner": bool(raw.get("IsProsumer")),
        "is_build_to_rent": bool(raw.get("IsBuildToRent")),
        "has_online_application": bool(raw.get("ApplyNowEnabled")),
        "specialties": set_bits(raw.get("ListingSpecialties"), SPECIALTY_BITS),
        "senior_minimum_age": positive(g(raw, "Specialty", "Senior", "MinimumAge", default=None)),
        "utilities_included": [UTILITIES[u] for u in as_list(raw.get("FreeUtilities")) if u in UTILITIES],
        "management_company": _company(raw.get("PropertyManagementCompany")),
        "agent": _agent(raw.get("ResidentialListingAgent"), raw.get("PropertyManagementCompany")),
        "floor_plans_count": len(plans),
        "units_listed_count": len(units),
        "floor_plans": plans,
        "fees": _fees(as_dict(payload).get("ListingTransparentFees")),
        "pet_policy": PET_POLICIES.get(raw.get("PetTolerance")),
        "pet_policies": _pet_policies(raw.get("PetPolicies")),
        "parking": _parking(raw.get("ParkingOptions")),
        "storage": _storage(raw.get("StoragePolicies")),
        "amenities": _amenity_groups(raw.get("CategorizedAmenities")),
        "income_limits": _income_limits(raw.get("IncomeRestrictions")),
        "schools": _schools(raw.get("Schools")),
        "updated_at": iso_utc(raw.get("DateLatest")),
    }
    if unshown:
        details["building_rating"] = positive(g(raw, "Rating", "PropertyBuildingRating", default=None))
        details["overall_rating"] = positive(g(raw, "Rating", "PreciseBlendedRating", default=None))
        details["home_facts"] = parse_home_facts(raw.get("MlsFeatures"))
    return details


def listing_point(details):
    """(latitude, longitude) of a parsed listing, or None when it has none."""
    lat, lng = details.get("latitude"), details.get("longitude")
    return (lat, lng) if lat is not None and lng is not None else None


# ---- scores ------------------------------------------------------------------------------

def parse_scores(payload):
    """The scores call -> {"walk", "transit", "drive", "bike": {score,
    label}, "sound": {score, label, traffic, airport, businesses}}; a score
    the site does not have for the point is None."""
    payload = as_dict(payload)
    scores = {name: None for name in ("walk", "transit", "drive", "bike", "sound")}
    for row in as_list(g(payload, "LocalScores", "Scores", default=None)):
        row = as_dict(row)
        name = SCORE_TYPES.get(row.get("Tagline"))
        if name and to_int(row.get("Score")) is not None:
            scores[name] = {"score": to_int(row.get("Score")), "label": text_or_none(row.get("Title"))}
    sound = as_dict(payload.get("SoundScore"))
    if to_int(sound.get("Score")) is not None:
        scores["sound"] = {"score": to_int(sound.get("Score")), "label": text_or_none(sound.get("Status")),
                           "traffic": text_or_none(sound.get("TrafficStatus")),
                           "airport": text_or_none(sound.get("AirportStatus")),
                           "businesses": text_or_none(sound.get("BusinessStatus"))}
    return scores if any(scores.values()) else None


# ---- reviews -----------------------------------------------------------------------------

def _review(raw):
    raw = as_dict(raw)
    return {
        "id": text_or_none(raw.get("ReviewKey")),
        "title": text_or_none(raw.get("Title")),
        "text": multiline(raw.get("ReviewTextFull")),
        "rating": positive(raw.get("Rating")),
        "author": text_or_none(raw.get("ReviewAuthor")),
        "date": iso_day((raw.get("SubmissionDateFormatted") or "").replace("/", "-")),
        "published_at": iso_utc(raw.get("SubmissionTime")),
        "is_verified_renter": bool(raw.get("IsVerifiedRenter")),
        "helpful_count": to_int(raw.get("TotalPositiveFeedBackCount")) or 0,
        "not_helpful_count": to_int(raw.get("TotalNegativeFeedBackCount")) or 0,
        "language": text_or_none(g(raw, "TranslationSummary", "OriginCultureName", default=None)),
        "responses": [{"id": text_or_none(c.get("CommentKey")), "text": multiline(c.get("CommentText")),
                       "published_at": iso_utc(c.get("SubmissionTime"))}
                      for c in as_list(raw.get("Comments")) if isinstance(c, dict)],
    }


def parse_reviews(payload):
    """The reviews call -> {"name", "reviews": every review, "highlights":
    the reviews the site picks out}, or None for a listing the site does
    not know (its answer has no PropertyName)."""
    payload = as_dict(payload)
    name = text_or_none(payload.get("PropertyName"))
    reviews = [_review(r) for r in as_list(payload.get("Reviews"))]
    if name is None and not reviews:
        return None
    highlights = [{"label": text_or_none(as_dict(r).get("MostReviewTypeDescription")), **_review(r)}
                  for r in as_list(payload.get("MostReviews"))]
    return {"name": name, "reviews": reviews, "highlights": highlights}


def rating_summary(reviews):
    """{"average": mean of the ratings to one decimal, "counts": {stars:
    reviews}} of a list of parsed reviews; the average is None for none."""
    ratings = [r["rating"] for r in reviews if r.get("rating")]
    counts = {str(stars): sum(1 for r in ratings if r == stars) for stars in (5, 4, 3, 2, 1)}
    return {"average": round(sum(ratings) / len(ratings), 1) if ratings else None, "counts": counts}


# ---- photos ------------------------------------------------------------------------------

def parse_photos(payload):
    """The photos call -> [{"link", "caption", "description"}]."""
    photos = []
    for item in as_list(as_dict(payload).get("Items")):
        item = as_dict(item)
        link = text_or_none(item.get("Url"))
        if link:
            photos.append({"link": link, "caption": text_or_none(item.get("AltText")),
                           "description": text_or_none(item.get("Description"))})
    return photos
