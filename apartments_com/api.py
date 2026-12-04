"""The /apartments-com/* endpoint functions (route_glue's route_table calls
them with the schema's loaded kwargs).

Caching (cache.cached_call) sits here, on the upstream pieces as well as on
the answers, so endpoints that read the same thing pay one fetch:

  apartments_com.place     what the site's search box makes of a location
                           text (its place id, bounds and country)
  apartments_com.search    one result page
  apartments_com.card      a listing's card: its link, name and first
                           photo. Details, reviews and photos all take the
                           link from it, and an unknown id is refused here
  apartments_com.listing   a listing in full, without its scores
  apartments_com.scores    the walk / transit / bike / sound scores of a
                           point. Kept apart from the listing, so a failed
                           scores call leaves `scores` null for one answer
                           and is asked again by the next
  apartments_com.reviews   every review of a listing in one sort order;
                           the pages are cut from it here, and a listing's
                           details take their renter rating and review
                           count from the newest-first row
  apartments_com.photos    a listing's photos

Countries. The site keeps the United States and Canada apart: a search is
answered for the country its `cb` cookie names. A location carries its
country (the resolver's answer). A company or a map box does not, so that
search is asked for the United States first and, when it finds nothing
there, for Canada.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

import config
from cache import cached_call
from apartments_com import cache_config as ttl
from apartments_com import parsers
from apartments_com import refs
from apartments_com.fetch import (ApartmentsComBadRequest, ApartmentsComNotFound, ApartmentsComUnresolved,
                                  ApartmentsComUpstreamError, company_geography, fetch_card, fetch_details,
                                  fetch_photos, fetch_reviews, fetch_scores, fetch_search, resolve_location,
                                  search_criteria)
from scraper_utils import fanout

_REVIEW_SORT_NAMES = {code: name for name, code in refs.REVIEW_SORTS.items()}
_BOX_TOLERANCE = 0.0005         # degrees: the site echoes a box rounded to five decimals
_NEWEST_FIRST = refs.REVIEW_SORTS["most_recent"]
SIDE_WORKERS = 8                # threads for a listing's second side call (its reviews, while its scores are read)


# ---- search ----------------------------------------------------------------------------

def _resolve_place(text):
    place = parsers.parse_location(resolve_location(text))
    if place is None:
        raise ApartmentsComNotFound(
            f"location {text!r} not found: give a city with its state (Austin, TX), a state or province (Texas or "
            "TX), a ZIP code, a neighborhood, an address or a university in the United States or Canada")
    return place


def _place(text):
    """The place a location text names (cached). Unknown -> NotFound."""
    text = refs.place_text(text)
    return cached_call("apartments_com.place", {"text": text.lower()}, _resolve_place, ttl.PLACE_CACHE)


def site_filters(data):
    """The validated search params -> (the site's Listing filters, its
    Options bits)."""
    listing = {}
    for name, key in (("min_price", "MinRentAmount"), ("max_price", "MaxRentAmount"), ("min_baths", "MinBaths"),
                      ("pets", "PetFriendly"), ("specialty", "Specialties"), ("min_rating", "Ratings"),
                      ("min_sqft", "MinSquareFeet"), ("max_sqft", "MaxSquareFeet"), ("move_in_date", "MoveInDate"),
                      ("keywords", "Keywords")):
        if data.get(name) is not None:
            listing[key] = data[name]
    # Bedrooms: the site counts a studio as -1 (0 is "any"). "At least a
    # studio" is every home, so a lone min_beds=0 sends nothing; "at most a
    # studio" is asked as -1 to -1.
    min_beds, max_beds = data.get("min_beds"), data.get("max_beds")
    if max_beds is not None:
        listing["MaxBeds"] = max_beds or refs.STUDIO_BEDS
        if max_beds == 0 or min_beds == 0:
            listing["MinBeds"] = refs.STUDIO_BEDS
    if min_beds:
        listing["MinBeds"] = min_beds
    # Lease length: the site ignores a longest lease sent without a shortest one.
    min_lease, max_lease = data.get("min_lease_months"), data.get("max_lease_months")
    if min_lease is not None or max_lease is not None:
        listing["MinLeaseTermsMonths"] = min_lease or 1
    if max_lease is not None:
        listing["MaxLeaseTermsMonths"] = max_lease
    if data.get("home_types"):
        listing["Style"] = sum(data["home_types"])
    if data.get("amenities"):
        listing["Amenities"] = sum(data["amenities"])
    return listing, sum(data.get("features") or [])


def _check_answer(payload, geography, box, listing, options=0, sort=0):
    """The site answers a body it cannot read with its default place and no
    filters, as if that had been asked. Such an answer is an error here,
    never a result page."""
    answered = parsers.search_geography_id(payload)
    if geography is not None and answered and answered != geography.get("ID"):
        raise ApartmentsComUpstreamError(f"the site answered another place ({answered}) than the one asked for")
    echoed = (payload.get("lastSearchCriteria") or {})
    if box is not None:
        corners = (echoed.get("Map") or {}).get("BoundingBox") or {}
        got = ((corners.get("LowerRight") or {}).get("Latitude"), (corners.get("UpperLeft") or {}).get("Longitude"),
               (corners.get("UpperLeft") or {}).get("Latitude"), (corners.get("LowerRight") or {}).get("Longitude"))
        asked = (box["south"], box["west"], box["north"], box["east"])
        if any(g is None or abs(g - a) > _BOX_TOLERANCE for g, a in zip(got, asked)):
            raise ApartmentsComUpstreamError("the site answered another map area than the one asked for")
    dropped = sorted(set(listing) - set(echoed.get("Listing") or {}))
    if (echoed.get("Options") or 0) != options:
        dropped.append("Options")
    if (echoed.get("SortOption") or 0) != sort:
        dropped.append("SortOption")
    if dropped:
        raise ApartmentsComUpstreamError(f"the site did not apply {', '.join(dropped)}")


def _search_in(country, page, sort, geography, box, listing, options):
    criteria = search_criteria(page, sort, geography, box, listing, options)
    payload = fetch_search(criteria, refs.COUNTRY_COOKIES[country])
    _check_answer(payload, geography, box, listing, options, sort)
    return payload


def _search_either_country(page, sort, geography, box, listing, options):
    """A company's or a map box's page: the United States first, Canada
    when nothing is found there. None when neither country knows the
    company."""
    answers = []
    for country in ("US", "CA"):
        try:
            payload = _search_in(country, page, sort, geography, box, listing, options)
        except ApartmentsComUnresolved:
            continue
        if (payload.get("results") or {}).get("hasResults"):
            return payload
        answers.append(payload)
    return answers[0] if answers else None


def _listings_search(**data):
    page, sort = data["page"], data["sort"]
    listing, options = site_filters(data)
    box = data.get("map_box")
    if data.get("location"):
        place = _place(data["location"])
        payload = _search_in(place["country"], page, sort, place["geography"], None, listing, options)
    elif data.get("company"):
        payload = _search_either_country(page, sort, company_geography(data["company"]), None, listing, options)
        if payload is None:
            raise ApartmentsComNotFound(f"company {data['company']} not found")
    else:
        payload = _search_either_country(page, sort, None, box, listing, options)
        if payload is None:
            raise ApartmentsComUpstreamError("the site could not place the map box")
    result = parsers.parse_search(payload, page)
    if box:
        result["location"].update(type="map_area", bounds=box)
    return result


def listings_search(**data):
    return cached_call("apartments_com.search", data, _listings_search, ttl.SEARCH_CACHE)


# ---- a listing's card (shared) -----------------------------------------------------------

def _fetch_card(listing_id):
    return parsers.parse_listing_card(fetch_card(listing_id))


def _card(listing_id):
    """A listing's link, name and first photo (cached). Unknown id -> NotFound."""
    return cached_call("apartments_com.card", {"listing_id": listing_id}, _fetch_card, ttl.CARD_CACHE)


# ---- listings/details --------------------------------------------------------------------

def _fetch_scores(latitude, longitude):
    return parsers.parse_scores(fetch_scores(latitude, longitude))


def _scores(point):
    """The scores of a listing's point (cached); None when it has no point
    or the scores call fails: the listing is answered without them."""
    if point is None:
        return None
    try:
        return cached_call("apartments_com.scores", {"latitude": point[0], "longitude": point[1]}, _fetch_scores,
                           ttl.SCORES_CACHE)
    except (ApartmentsComUpstreamError, ApartmentsComNotFound, ApartmentsComBadRequest) as e:
        # a 404 / 400 of this side call too: it must not be read as "listing not found" / "bad listing id"
        print(f"apartments-com: scores of {point} skipped: {type(e).__name__}: {e}")
        return None


_side_pool = None
_side_pool_lock = threading.Lock()


def _pool():
    """The long-lived workers for a listing's side calls. Long-lived, so
    each worker keeps its own HTTP session between calls."""
    global _side_pool
    with _side_pool_lock:
        if _side_pool is None:
            _side_pool = ThreadPoolExecutor(max_workers=SIDE_WORKERS, thread_name_prefix="apartments-com-side")
        return _side_pool


def _listing(listing_id):
    """A listing in full, without its scores: the detail call and the card
    side by side. An unknown id is the card's NotFound."""
    raw, card = fanout.on_pool_caller_first(_pool(), [lambda: fetch_details(listing_id), lambda: _card(listing_id)])
    details = parsers.parse_details(raw, card, unshown=config.APARTMENTS_COM_UNSHOWN_FIELDS)
    if details is None:
        raise ApartmentsComNotFound(f"listing {listing_id} not found")
    return details


def _renter_reviews(listing_id):
    """(average rating, review count) of a listing from its reviews
    (cached with the reviews endpoint's first page); None when that call
    fails: the listing keeps the site's whole-star rating."""
    try:
        reviews = _reviews(listing_id, _NEWEST_FIRST)["reviews"]
    except (ApartmentsComUpstreamError, ApartmentsComNotFound, ApartmentsComBadRequest) as e:
        print(f"apartments-com: reviews of {listing_id} skipped: {type(e).__name__}: {e}")
        return None
    return parsers.rating_summary(reviews)["average"], len(reviews)


def listings_details(listing_id):
    details = dict(cached_call("apartments_com.listing", {"listing_id": listing_id}, _listing, ttl.LISTING_CACHE))
    point = parsers.listing_point(details)
    if details["renter_rating"] is None:            # a listing nobody has reviewed: one side call
        details["scores"] = _scores(point)
        return details
    details["scores"], rated = fanout.on_pool_caller_first(
        _pool(), [lambda: _scores(point), lambda: _renter_reviews(listing_id)])
    if rated and rated[1]:
        details["renter_rating"], details["reviews_count"] = rated
    return details


# ---- listings/reviews --------------------------------------------------------------------

def _fetch_reviews(listing_id, sort):
    parsed = parsers.parse_reviews(fetch_reviews(listing_id, sort))
    if parsed is None:
        raise ApartmentsComNotFound(f"listing {listing_id} not found")
    return parsed


def _reviews(listing_id, sort):
    """Every review of a listing in one sort order (cached)."""
    return cached_call("apartments_com.reviews", {"listing_id": listing_id, "sort": sort}, _fetch_reviews,
                       ttl.REVIEWS_CACHE)


def listings_reviews(listing_id, sort, page):
    card = _card(listing_id)
    parsed = _reviews(listing_id, sort)
    reviews, size = parsed["reviews"], parsers.REVIEWS_PAGE_SIZE
    summary = parsers.rating_summary(reviews)
    return {
        "id": listing_id,
        "name": parsed["name"] or card["name"],
        "link": card["link"],
        "sort": _REVIEW_SORT_NAMES.get(sort, sort),
        "reviews_count": len(reviews),
        "renter_rating": summary["average"],
        "rating_counts": summary["counts"],
        "highlights": parsed["highlights"],
        "reviews": reviews[(page - 1) * size: page * size],
        "pagination": {"page": page, "items_per_page": size, "total_pages": -(-len(reviews) // size),
                       "total_count": len(reviews)},
    }


# ---- listings/photos ---------------------------------------------------------------------

def _fetch_photos(listing_id):
    payload = fetch_photos(listing_id)
    if payload is None:
        raise ApartmentsComNotFound(f"listing {listing_id} not found")
    return parsers.parse_photos(payload)


def listings_photos(listing_id):
    card = _card(listing_id)
    photos = cached_call("apartments_com.photos", {"listing_id": listing_id}, _fetch_photos, ttl.PHOTOS_CACHE)
    return {
        "id": listing_id,
        "name": card["name"],
        "link": card["link"],
        "photos_count": len(photos),
        "photos": photos,
    }
