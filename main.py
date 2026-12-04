"""Use the scraper straight from Python, no server needed.

    python main.py

Each call validates its params with the same schema the API uses (so the
defaults apply) and returns the same JSON the API does, except that a list
keeps its `pagination` block instead of next / previous links. The results
are written to output/*.json.
"""
import json
import os

from apartments_com import api, schemas
from schema_fields import load_query

os.makedirs("output", exist_ok=True)


def run(schema_cls, impl, **params):
    data, error = load_query(schema_cls, {k: str(v) for k, v in params.items()})
    if error:
        raise ValueError(error)
    return impl(**data)


def save(name, data):
    path = os.path.join("output", name)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved {path}")


if __name__ == "__main__":
    # A listing in full: rents, floor plans and units, fees, pet policy, amenities, schools, scores and contacts
    save("listings_details.json", run(schemas.ListingsDetailsSchema, api.listings_details, listing_id='qrrgncw'))

    # Rentals in Beverly Hills, CA, 40 a page: rent, beds, baths, photos, amenities and the manager
    save("listings_search.json", run(schemas.ListingsSearchSchema, api.listings_search, location='Beverly Hills, CA'))

    # The listing's renter reviews, 50 a page: rating, text, author, date and the manager's replies
    save("listings_reviews.json", run(schemas.ListingsReviewsSchema, api.listings_reviews, listing_id='qrrgncw'))

    # Every photo of the listing, with its caption
    save("listings_photos.json", run(schemas.ListingsPhotosSchema, api.listings_photos, listing_id='qrrgncw'))
