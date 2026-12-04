"""apartments.com transport: plain curl_cffi with chrome TLS on the JSON
calls the site's own pages make. No browser and no browser cookie. One
session per request thread on the exit config.APARTMENTS_COM_EXIT names
(the server's own IP in production); a retryable failure drops the
session, so the retry rides a fresh connection.

The site's pages (search pages, listing pages) sit behind a bot check that
plain HTTP does not pass. The JSON calls below are not behind it: each one
answered without any cookie on 2026-12-03, from the server's own IP too.

  GET  /api/shared/antiforgery/token
        {"token": <JWT>}: the page's anti-forgery token, valid 24 hours
        (its own nbf / exp) from any address. Every POST below carries it
        in x-csrf-token, as the page does; the search call answers HTTP 403
        with an empty body without it.
  POST /services/geography/smartsearch      {"queryText", "searchInPlace"}
        what the search box does with free text: the place it names
        (SearchCriteria.Geography) with SmartSearchParsedStatus 2, or
        status 1 and a geography without an ID when it names none.
  POST /api/listing-search                  the search criteria
        one result page: 40 cards as HTML (results.placardsHtml), every
        map pin of the search (map.pins), the counts and the paging. A page
        past the end answers the last page again (paging.page says which).
        The `cb` cookie picks the country: 1 = United States, 2 = Canada.
        A Canadian place without cb=2 answers no results, a US place with
        it HTTP 422 {"error": "Location could not be resolved"}.
  POST /services/property/feeDetail         {"ListingKey", "MarketingBrand": 1}
        the listing in full (ListingDetail) with its fee table
        (ListingTransparentFees). Without MarketingBrand: HTTP 404. An
        unknown listing: HTTP 200 with the empty fee table alone.
  POST /api/listing-search/info-card?listingKey=<id>
        the listing's card: its link, name, address, first photo, the
        special-offer badge. Unknown listing: HTTP 404.
  POST /services/reviews/profile/get        {"ListingKeys": [id], "SortType"}
        every review of the listing in one answer. A listing without
        reviews has no Reviews key; an unknown one has no PropertyName.
  POST /services/property/media             {"ListingKey"}
        the listing's photos. Unknown listing: HTTP 204.
  POST /services/geography/vendorscore      {"VendorProviders": 255, "Location"}
        the walk / transit / drive / bike scores and the sound score of a
        point (255 asks for all of them).

Every call is stateless: the session's cookie jar is emptied before each
request, so nothing the site sets is ever sent back.

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  ApartmentsComUpstreamError  transport failure / 5xx / unexpected body   retryable
  ApartmentsComBlocked        403 / 429 / an "Access Denied" page          retryable
  ApartmentsComBadRequest     the site rejected the parameters (400)      never retried
  ApartmentsComNotFound       unknown listing                             never retried
  ApartmentsComUnresolved     the search could not place its location     never retried
"""
import base64
import json
import threading

import config
import egress
import identity_pool
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
from apartments_com.refs import SITE
from scraper_utils import retry, sessions

IMPERSONATE = "chrome"
TIMEOUT = 25

TOKEN_URL = SITE + "/api/shared/antiforgery/token"
RESOLVE_URL = SITE + "/services/geography/smartsearch"
SEARCH_URL = SITE + "/api/listing-search"
CARD_URL = SITE + "/api/listing-search/info-card"
DETAILS_URL = SITE + "/services/property/feeDetail"
REVIEWS_URL = SITE + "/services/reviews/profile/get"
PHOTOS_URL = SITE + "/services/property/media"
SCORES_URL = SITE + "/services/geography/vendorscore"

MARKETING_BRAND = 1             # apartments.com itself; the detail call answers 404 without it
ALL_SCORES = 255                # VendorProviders: every score the listing page shows
COMPANY_GEOGRAPHY = 16          # GeographyType of a management company
TOKEN_REFRESH_INTERVAL = 60     # seconds between two refreshes of a refused token
TOKEN_EXPIRY_MARGIN = 600       # seconds before its own `exp` a token is given up

# The headers of the page's own JSON calls (samples/calls/p10-03-www_profile_get.request.json).
# The session adds user-agent, the sec-ch-ua hints, accept-language and accept-encoding.
JSON_HEADERS = {
    "accept": "application/json, text/javascript, */*; q=0.01",
    "content-type": "application/json",
    "origin": SITE,
    "priority": "u=1, i",
    "referer": SITE + "/",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "x-requested-with": "XMLHttpRequest",
}
TOKEN_HEADERS = {
    "accept": "application/json",
    "priority": "u=1, i",
    "referer": SITE + "/",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}


class ApartmentsComUpstreamError(UpstreamError):
    """Transport failure, 5xx or an unexpected payload — retryable."""


class ApartmentsComBlocked(ApartmentsComUpstreamError, Blocked):
    """403 / 429, or a refusal page where JSON was expected — retryable."""


class ApartmentsComBadRequest(BadRequest):
    """The site rejected the parameters (HTTP 400) — never retried."""


class ApartmentsComNotFound(NotFound):
    """No such listing — never retried."""


class ApartmentsComUnresolved(ApartmentsComNotFound):
    """The search could not place its location (HTTP 422) — never retried."""


# ---- sessions ------------------------------------------------------------------------

# One curl session per request thread (a curl handle must not be shared
# across threads). It holds the connection only: the token lives in the pool.
_local = threading.local()


def _session():
    return sessions.thread_session(
        _local, lambda: egress.exit_session(config.APARTMENTS_COM_EXIT, impersonate=IMPERSONATE))


def _drop_session():
    """Close the thread's session so the retry rides a fresh connection / exit."""
    sessions.drop(_local)


def _retrying(fn):
    """fn() under the shared retry policy: only ApartmentsComUpstreamError
    (Blocked included) is retried; NotFound and BadRequest surface at once."""
    return retry.run(fn, config, ApartmentsComUpstreamError, lambda e: _drop_session())


# ---- one request ---------------------------------------------------------------------

def _is_refusal_page(text):
    return "Access Denied" in text[:600] or "sec-if-cpt" in text[:4000]


def _read(resp, label, empty=()):
    """The decoded JSON object of a 200; None for a status listed in
    `empty`. 404 -> NotFound, 422 -> Unresolved, 400 -> BadRequest, 403 /
    429 and a refusal page -> Blocked, anything else -> upstream error."""
    status = resp.status_code
    if status in empty:
        return None
    if status == 404:
        raise ApartmentsComNotFound(f"{label} not found")
    if status == 422:
        raise ApartmentsComUnresolved(f"{label}: the site could not place the location")
    if status == 400:
        raise ApartmentsComBadRequest(f"the site rejected {label}")
    if status in (403, 429):
        raise ApartmentsComBlocked(f"HTTP {status} for {label}")
    if status != 200:
        raise ApartmentsComUpstreamError(f"HTTP {status} for {label}")
    try:
        payload = resp.json()
    except Exception:
        text = resp.text or ""
        if _is_refusal_page(text):
            raise ApartmentsComBlocked(f"refusal page for {label}")
        raise ApartmentsComUpstreamError(f"non-JSON answer for {label}: {text[:120]!r}")
    if not isinstance(payload, dict):
        raise ApartmentsComUpstreamError(f"unexpected payload for {label}: {str(payload)[:120]!r}")
    return payload


def _send(method, url, label, headers, body=None, params=None):
    sess = _session()
    sess.cookies.clear()            # stateless: nothing the site set goes back
    data = json.dumps(body, separators=(",", ":")) if body is not None else None
    try:
        return sess.request(method, url, params=params, data=data, headers=headers, timeout=TIMEOUT)
    except Exception as e:
        raise ApartmentsComUpstreamError(f"request failed for {label}: {type(e).__name__}: {e}")


# ---- the anti-forgery token ------------------------------------------------------------

def token_expiry(token):
    """The wall-clock second a token is given up: its own `exp` minus a
    margin. None when the token does not say."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return float(claims["exp"]) - TOKEN_EXPIRY_MARGIN
    except Exception:
        return None


def _mint_token(key, hint):
    try:
        payload = _read(_send("GET", TOKEN_URL, "the token", TOKEN_HEADERS), "the token")
    except (ApartmentsComNotFound, ApartmentsComBadRequest) as e:
        # a 404 / 400 / 422 here is the site's own failure, never the caller's "not found" or "bad request"
        raise ApartmentsComUpstreamError(f"the token call failed: {e}")
    token = payload.get("token")
    if not isinstance(token, str) or not token:
        raise ApartmentsComUpstreamError(f"the token call answered no token: {str(payload)[:120]!r}")
    return identity_pool.Identity(token, expires_at=token_expiry(token))


# One token for every thread (64 request threads would otherwise fetch 64).
# A refused token is replaced once for all of them; a block wave is not a
# token problem, so two refreshes are at least a minute apart.
_tokens = identity_pool.Pool("apartments-com-token", _mint_token,
                             max_age=lambda: config.APARTMENTS_COM_TOKEN_MAX_AGE,
                             min_interval=TOKEN_REFRESH_INTERVAL)


def _post(url, body, label, cookie=None, params=None, empty=()):
    """One JSON call as the page sends it -> the decoded answer."""
    def once():
        token = _tokens.get()
        headers = {**JSON_HEADERS, "x-csrf-token": token.value}
        if cookie:
            headers["cookie"] = cookie
        resp = _send("POST", url, label, headers, body=body, params=params)
        if resp.status_code == 403 and not resp.content:
            # how the site refuses a missing or dead token (a block answers a page)
            _tokens.get(replace=token)
            raise ApartmentsComBlocked(f"the token was refused for {label}")
        return _read(resp, label, empty=empty)
    return _retrying(once)


# ---- the calls -------------------------------------------------------------------------

def resolve_location(text):
    """What the site's search box makes of free text -> its SearchCriteria
    (Geography, SmartSearchParsedStatus, and the filters it read), or None
    when the site cannot read the text at all: a bare state code (TX, CA,
    ON) is answered {"Success": false, "Message": "We couldn't process your
    text query. Please try a different query."}, which names no place."""
    payload = _post(RESOLVE_URL, {"queryText": text, "searchInPlace": True}, f"location {text!r}")
    criteria = payload.get("SearchCriteria")
    if criteria is None and payload.get("Success") is False:
        return None
    if not isinstance(criteria, dict):
        raise ApartmentsComUpstreamError(f"location {text!r} answered no criteria: {str(payload)[:120]!r}")
    return criteria


def company_geography(company_id):
    """The Geography of a management company's listings."""
    return {"GeographyType": COMPANY_GEOGRAPHY, "ID": company_id}


def search_criteria(page=1, sort=0, geography=None, box=None, listing=None, options=0):
    """The body of the search call. `geography` is the site's own object
    (the resolver's, or company_geography); without one the search is the
    map `box` {"south", "west", "north", "east"}. `listing` holds the
    site's own filter names (Listing.*), `options` its feature bits."""
    criteria = {"Listing": dict(listing or {}), "Paging": {"Page": page}, "SortOption": sort, "Options": options}
    if geography is not None:
        criteria["Geography"] = geography
    else:
        criteria["Map"] = {"BoundingBox": {
            "UpperLeft": {"Latitude": box["north"], "Longitude": box["west"]},
            "LowerRight": {"Latitude": box["south"], "Longitude": box["east"]}}}
    return criteria


def fetch_search(criteria, country_cookie):
    """One result page for the site's search criteria, in the country the
    `cb` cookie names ("1" United States, "2" Canada)."""
    payload = _post(SEARCH_URL, criteria, "search", cookie=f"cb={country_cookie}")
    if not isinstance(payload.get("results"), dict):
        raise ApartmentsComUpstreamError(f"search answered no results: {str(payload)[:120]!r}")
    return payload


def fetch_card(listing_id):
    """A listing's card (link, name, address, photo). Unknown id -> NotFound."""
    try:
        return _post(CARD_URL, {}, f"listing {listing_id}", params={"listingKey": listing_id})
    except ApartmentsComNotFound:
        raise ApartmentsComNotFound(f"listing {listing_id} not found")


def fetch_details(listing_id):
    """A listing in full. An unknown id answers without ListingDetail."""
    return _post(DETAILS_URL, {"ListingKey": listing_id, "MarketingBrand": MARKETING_BRAND}, f"listing {listing_id}")


def fetch_reviews(listing_id, sort):
    """Every review of a listing, sorted by the site (`sort` is its SortType)."""
    return _post(REVIEWS_URL, {"ListingKeys": [listing_id], "SortType": sort}, f"reviews of {listing_id}")


def fetch_photos(listing_id):
    """A listing's photos; None for an id the site does not know."""
    return _post(PHOTOS_URL, {"ListingKey": listing_id}, f"photos of {listing_id}", empty=(204,))


def fetch_scores(latitude, longitude):
    """The walk / transit / drive / bike scores and the sound score of a point."""
    body = {"VendorProviders": ALL_SCORES, "Location": {"latitude": latitude, "longitude": longitude}}
    return _post(SCORES_URL, body, f"scores of {latitude},{longitude}")
