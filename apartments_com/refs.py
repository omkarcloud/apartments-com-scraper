"""Reference resolvers, link builders and the choice tables for /apartments-com/*.

ONE param per input: `listing_id` accepts a listing id OR an apartments.com
listing link; `company` a management company id OR its apartments.com
link. Resolvers raise ValueError with a user-facing message (RefField turns
it into a 400).

Identifier shapes (www.apartments.com, 2026-12-03, 1,061 search cards read):
  * listing   7 lower-case letters and digits (940ms65, zbgvyxy), the last
              segment of a listing link: /<name-city-st>/<id>/. The link
              may carry a fragment or a query (the share link does).
  * company   the same shape (9p24s85), the last segment of a company
              link: /pmc/<name>/<id>/, or /property-management/<name>/<id>/
              (the address of a company's search, which listings/search
              returns as its `link`).

The choice tables hold the site's own codes. Every code was sent to the
site's search call and seen changing the answer (2026-12-03); a code that
is not here was either ignored by the site or never seen.
"""
import re
from urllib.parse import unquote, urlparse

SITE = "https://www.apartments.com"
HOSTS = ("apartments.com",)

KEY_RE = re.compile(r"^[a-z0-9]{7}$")

_LISTING_HELP = ("Must be a listing id (940ms65) or an apartments.com listing link "
                 "(https://www.apartments.com/loyola-junction-i-austin-tx/940ms65/).")
_COMPANY_HELP = ("Must be a management company id (9p24s85) or an apartments.com company link "
                 "(https://www.apartments.com/pmc/gallery-residential/9p24s85/).")
_MAP_BOX_HELP = ("Must be four numbers, south,west,north,east: the latitude and longitude of the box's "
                 "south-west corner, then of its north-east corner (30.25,-97.76,30.29,-97.72).")

# Path words that open a section of the site, never a listing.
_NOT_A_LISTING = {"pmc", "property-management", "local-guide", "rental-manager", "blog", "sitemap", "about", "grow",
                  "services", "api"}
# Path words that open a management company's page or its search.
_COMPANY_SECTIONS = ("pmc", "property-management")


def _site_segments(value):
    """The path segments of an apartments.com link (None when the value is
    no link); a link to another host raises ValueError."""
    if not value.startswith(("http://", "https://", "//", "www.apartments.com/", "apartments.com/")):
        return None
    url = value
    if url.startswith("//"):
        url = "https:" + url
    elif not url.startswith("http"):
        url = "https://" + url
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in HOSTS):
        raise ValueError("Must be an apartments.com link.")
    return [s for s in unquote(parsed.path or "/").split("/") if s]


def resolve_listing(value):
    """Listing id or listing link -> the listing id."""
    value = (value or "").strip()
    segments = _site_segments(value)
    if segments is not None:
        if len(segments) >= 2 and segments[0].lower() not in _NOT_A_LISTING and KEY_RE.match(segments[-1].lower()):
            return segments[-1].lower()
        raise ValueError(_LISTING_HELP)
    if KEY_RE.match(value.lower()):
        return value.lower()
    raise ValueError(_LISTING_HELP)


def resolve_company(value):
    """Company id or company link -> the company id."""
    value = (value or "").strip()
    segments = _site_segments(value)
    if segments is not None:
        if len(segments) >= 2 and segments[0].lower() in _COMPANY_SECTIONS and KEY_RE.match(segments[-1].lower()):
            return segments[-1].lower()
        raise ValueError(_COMPANY_HELP)
    if KEY_RE.match(value.lower()):
        return value.lower()
    raise ValueError(_COMPANY_HELP)


def resolve_map_box(value):
    """'south,west,north,east' -> {"south", "west", "north", "east"} (floats)."""
    parts = [p.strip() for p in (value or "").split(",")]
    if len(parts) != 4:
        raise ValueError(_MAP_BOX_HELP)
    try:
        south, west, north, east = (float(p) for p in parts)
    except ValueError:
        raise ValueError(_MAP_BOX_HELP)
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError(_MAP_BOX_HELP)
    return {"south": south, "west": west, "north": north, "east": east}


def company_link(key, name=None):
    """A company's page. The site answers any text in the name segment."""
    if not key:
        return None
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-") or "company"
    return f"{SITE}/pmc/{slug}/{key}/"


# ---- search: the site's codes ----------------------------------------------------------

SORTS = {                       # SortOption
    "default": 0,
    "rent_high_to_low": 1,
    "rent_low_to_high": 2,
    "has_video": 4,
    "has_3d_tour": 6,
    "last_updated": 8,
}

HOME_TYPES = {                  # Listing.Style, bits that add up
    "apartments": 1,
    "houses": 2,
    "condos": 4,
    "townhomes": 16,
}

PETS = {                        # Listing.PetFriendly
    "dog": 1,
    "cat": 2,
    "dog_and_cat": 3,
    "any": 4,
}

SPECIALTIES = {                 # Listing.Specialties, one at a time
    "senior": 1,
    "military": 2,
    "student": 4,
    "corporate": 8,
    "short_term": 16,
    "low_income": 32,
    "luxury": 64,
    "cheap": 128,
    "rent_specials": 256,
}

MIN_RATINGS = {                 # Listing.Ratings: 16 = five stars, 8 = four stars
    "4": 24,
    "5": 16,
}

AMENITIES = {                   # Listing.Amenities, bits that add up (a listing must have every one)
    "washer_dryer_in_unit": 2,
    "dishwasher": 4,
    "air_conditioning": 16,
    "balcony": 32,
    "fireplace": 64,
    "furnished": 128,
    "fitness_center": 256,
    "pool": 512,
    "playground": 16384,
    "parking": 65536,
    "wheelchair_access": 131072,
    "elevator": 524288,
    "washer_dryer_hookups": 1048576,
    "laundry_facilities": 2097152,
    "utilities_included": 4194304,
    "lofts": 8388608,
    "doorman": 16777216,
    "gated": 33554432,
    "concierge": 67108864,
    "clubhouse": 134217728,
    "controlled_access": 268435456,
    "business_center": 536870912,
    "garage": 1073741824,
    "patio": 2147483648,
    "hardwood_floors": 4294967296,
    "den": 8589934592,
    "office": 17179869184,
    "yard": 34359738368,
    "walk_in_closets": 68719476736,
    "basement": 137438953472,
    "ev_charging": 274877906944,
    "storage_units": 70368744177664,
    "high_ceilings": 4503599627370496,
    "dog_park": 18014398509481984,
}

FEATURES = {                    # Options, bits that add up (a listing must have every one)
    "new": 2,
    "by_owner": 8,
    "rooms_for_rent": 128,
    "online_applications": 256,
    "3d_tour": 2048,
    "in_person_tour": 16384,
    "self_guided_tour": 32768,
}

STUDIO_BEDS = -1                # Listing.MinBeds / MaxBeds for a studio (0 means "any")

REVIEW_SORTS = {                # SortType of the reviews call
    "most_recent": 1,
    "most_helpful": 2,
    "rating_low_to_high": 4,
    "rating_high_to_low": 8,
}

COUNTRY_COOKIES = {"US": "1", "CA": "2"}     # the `cb` cookie: which country a search answers for
COUNTRY_CODES = {"USA": "US", "CAN": "CA", "US": "US", "CA": "CA"}

# A state or province as the site's search box reads it. A bare code (TX) is a text the
# site cannot process at all, and three names land on a smaller place of the same name
# (Oklahoma: Oklahoma County; Wyoming: Wyoming, MI; New Brunswick: New Brunswick, NJ).
# Each is sent as a text the site reads as the state or province itself (each one proven
# on 2026-12-04: /ok/, /wy/, /nb/, /tx/ …). Left out: LA (Louisiana, or Los Angeles?) and
# YT (no text the site reads as Yukon; Whitehorse, YT has no rentals).
PLACE_TEXTS = {
    "al": "Alabama", "ak": "Alaska", "az": "Arizona", "ar": "Arkansas", "ca": "California",
    "co": "Colorado", "ct": "Connecticut", "de": "Delaware", "dc": "Washington, DC", "fl": "Florida",
    "ga": "Georgia", "hi": "Hawaii", "id": "Idaho", "il": "Illinois", "in": "Indiana", "ia": "Iowa",
    "ks": "Kansas", "ky": "Kentucky", "me": "Maine", "md": "Maryland", "ma": "Massachusetts",
    "mi": "Michigan", "mn": "Minnesota", "ms": "Mississippi", "mo": "Missouri", "mt": "Montana",
    "ne": "Nebraska", "nv": "Nevada", "nh": "New Hampshire", "nj": "New Jersey", "nm": "New Mexico",
    "ny": "New York", "nc": "North Carolina", "nd": "North Dakota", "oh": "Ohio", "ok": "Oklahoma State",
    "or": "Oregon", "pa": "Pennsylvania", "ri": "Rhode Island", "sc": "South Carolina", "sd": "South Dakota",
    "tn": "Tennessee", "tx": "Texas", "ut": "Utah", "vt": "Vermont", "va": "Virginia", "wa": "Washington",
    "wv": "West Virginia", "wi": "Wisconsin", "wy": "Wyoming State",
    "on": "Ontario", "qc": "Quebec", "bc": "British Columbia", "ab": "Alberta", "mb": "Manitoba",
    "sk": "Saskatchewan", "ns": "Nova Scotia", "nb": "New Brunswick Province", "nl": "Newfoundland and Labrador",
    "pe": "Prince Edward Island", "nt": "Northwest Territories", "nu": "Nunavut",
    "oklahoma": "Oklahoma State", "wyoming": "Wyoming State", "new brunswick": "New Brunswick Province",
}


def place_text(text):
    """The text to send the site's search box for a location: a state or province
    named by its code, or by a name the site reads as a smaller place, becomes the
    text the site reads as the state; any other text is sent as it is."""
    return PLACE_TEXTS.get(" ".join(text.split()).lower(), text)


def bits(names, table):
    """The sum of the codes of `names` in `table` (0 for none)."""
    total = 0
    for name in names or ():
        total |= table[name]
    return total
