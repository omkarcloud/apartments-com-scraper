"""Cache TTL per /apartments-com/* surface (cache.py, keyed on the validated
params). Rents and availability are what move on this site: a community's
pricing feed is refreshed through the day (a listing's own `updated_at`).
"""
from datetime import timedelta

# a place the search box resolved (its id, bounds and country): a city or
# a ZIP code does not move
PLACE_CACHE = timedelta(days=7)
# listings/search pages: the rents on a card and the order follow the
# listings' own updates
SEARCH_CACHE = timedelta(hours=1)
# a listing's card (its link, name and first photo): changes when the
# listing is renamed or taken down
CARD_CACHE = timedelta(hours=12)
# listings/details: rents, available units and the current special
LISTING_CACHE = timedelta(hours=3)
# the walk / transit / bike / sound scores of a point: properties of the
# neighborhood, recomputed by their vendors a few times a year
SCORES_CACHE = timedelta(days=30)
# listings/reviews: a community gains a review every few weeks
REVIEWS_CACHE = timedelta(hours=6)
# listings/photos: the gallery changes with a re-shoot
PHOTOS_CACHE = timedelta(hours=24)
