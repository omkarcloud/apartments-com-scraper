"""Marshmallow request schemas for every /apartments-com/* route.

ONE param per input (never a sibling `url` / `id` pair):

    listing_id   a listing id (940ms65) OR an apartments.com listing link
    company      a management company id (9p24s85) OR its apartments.com link

A search names its area in exactly one of three ways:

    location     free text, as typed into the site's search box: a city
                 ("Austin, TX"), a ZIP code, a neighborhood, an address, a
                 university. The site's own resolver places it, in the
                 United States or Canada.
    company      every listing of one management company
    map_box      south,west,north,east: every listing inside a box

Every filter is one the site's own search call was seen to apply
(refs.py); a value the site ignores is refused here.
"""
from marshmallow import ValidationError, fields, validate, validates_schema

from schema_fields import (BaseSchema, ChoiceField, CommaListField, DateField, PageField, PositiveInt, RefField,
                           StrippedString)
from apartments_com import refs
from scraper_utils.schema import max_length as _max_length

MAX_PAGE = 500              # the largest search seen has 89 pages; a page past the end is an empty page
MAX_REVIEWS_PAGE = 200
MAX_MIN_BEDS = 4            # the site's own bed filter ends at "4+": 4 as a lower bound is "4 or more",
MAX_MAX_BEDS = 3            # and as an upper bound it is no bound at all (the site answers every home)
MAX_BATHS = 3               # the site's own bath filter ends at "3+"
MAX_RENT = 100000
MAX_SQFT = 20000
MAX_LEASE_MONTHS = 24
MAX_LOCATION_LENGTH = 120
MAX_KEYWORDS_LENGTH = 100


class ListingRefField(RefField):
    resolver = staticmethod(refs.resolve_listing)


class CompanyRefField(RefField):
    resolver = staticmethod(refs.resolve_company)


class MapBoxField(RefField):
    """'south,west,north,east' -> {"south", "west", "north", "east"}."""
    resolver = staticmethod(refs.resolve_map_box)


class DefaultedChoice(ChoiceField):
    """A choice whose empty value means its default, as a missing one does
    (StrippedString hands back None for `?sort=`)."""

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        if value is None and self.load_default is not None and not callable(self.load_default):
            return self.load_default
        return value


class BedsField(fields.Integer):
    """A bedroom count, from 0 (studio) to `highest`."""

    def __init__(self, highest, **kwargs):
        kwargs.setdefault("load_default", None)
        kwargs.setdefault("validate", validate.Range(
            min=0, max=highest, error=f"Must be a whole number from 0 (studio) to {highest}."))
        super().__init__(strict=False, **kwargs)


def _names(table):
    return ", ".join(table)


class ListingsSearchSchema(BaseSchema):
    location = StrippedString(load_default=None, validate=_max_length(MAX_LOCATION_LENGTH), metadata={
        "description": "where to search, as typed into the site's search box: a city (Austin, TX), a state or "
                       "province (Texas or TX), a ZIP code, a neighborhood, an address or a university, in the "
                       "United States or Canada. Give exactly one of location, company or map_box"})
    company = CompanyRefField(required=False, load_default=None, metadata={
        "description": "every listing of one management company: its id (dv0gtnl) or its apartments.com link"})
    map_box = MapBoxField(required=False, load_default=None, metadata={
        "description": "every listing inside a box: south,west,north,east as latitudes and longitudes "
                       "(30.25,-97.76,30.29,-97.72)"})
    min_price = PositiveInt(max_value=MAX_RENT, metadata={"description": "lowest monthly rent, whole dollars"})
    max_price = PositiveInt(max_value=MAX_RENT, metadata={"description": "highest monthly rent, whole dollars"})
    min_beds = BedsField(MAX_MIN_BEDS, metadata={"description": "fewest bedrooms, 0 (studio) to 4 (4 or more)"})
    max_beds = BedsField(MAX_MAX_BEDS, metadata={"description": "most bedrooms, 0 (studio only) to 3"})
    min_baths = PositiveInt(max_value=MAX_BATHS, metadata={"description": "fewest bathrooms: 1, 2 or 3"})
    home_types = CommaListField(value_map=refs.HOME_TYPES, max_items=len(refs.HOME_TYPES), metadata={
        "description": f"comma-separated, any of: {_names(refs.HOME_TYPES)}"})
    pets = ChoiceField(dict(refs.PETS), metadata={
        "description": "listings that allow pets: dog, cat, dog_and_cat or any"})
    specialty = ChoiceField(dict(refs.SPECIALTIES), metadata={
        "description": f"one kind of housing: {_names(refs.SPECIALTIES)}"})
    amenities = CommaListField(value_map=refs.AMENITIES, max_items=len(refs.AMENITIES), metadata={
        "description": f"comma-separated; a listing must have every one: {_names(refs.AMENITIES)}"})
    features = CommaListField(value_map=refs.FEATURES, max_items=len(refs.FEATURES), metadata={
        "description": f"comma-separated; a listing must match every one: {_names(refs.FEATURES)}"})
    min_rating = ChoiceField(dict(refs.MIN_RATINGS), metadata={
        "description": "lowest renter rating in stars: 4 or 5"})
    min_sqft = PositiveInt(max_value=MAX_SQFT, metadata={"description": "smallest floor area in square feet"})
    max_sqft = PositiveInt(max_value=MAX_SQFT, metadata={"description": "largest floor area in square feet"})
    move_in_date = DateField(bound="future", metadata={
        "description": "available to move in by this date, YYYY-MM-DD"})
    min_lease_months = PositiveInt(max_value=MAX_LEASE_MONTHS, metadata={
        "description": "shortest lease offered, in months"})
    max_lease_months = PositiveInt(max_value=MAX_LEASE_MONTHS, metadata={
        "description": "longest lease offered, in months"})
    keywords = StrippedString(load_default=None, validate=_max_length(MAX_KEYWORDS_LENGTH), metadata={
        "description": "words a listing must mention (rooftop)"})
    sort = DefaultedChoice(dict(refs.SORTS), load_default=refs.SORTS["default"], metadata={
        "description": f"{_names(refs.SORTS)}"})
    page = PageField(max_page=MAX_PAGE, metadata={"description": "page number, from 1; 40 listings a page"})

    @validates_schema
    def _one_area(self, data, **kwargs):
        given = [name for name in ("location", "company", "map_box") if data.get(name)]
        if not given:
            raise ValidationError("Give a location, a company or a map_box.", "location")
        if len(given) > 1:
            raise ValidationError(f"Give only one of location, company and map_box (got {', '.join(given)}).", given[1])

    @validates_schema
    def _ranges(self, data, **kwargs):
        for low, high in (("min_price", "max_price"), ("min_beds", "max_beds"), ("min_sqft", "max_sqft"),
                          ("min_lease_months", "max_lease_months")):
            if data.get(low) is not None and data.get(high) is not None and data[low] > data[high]:
                raise ValidationError(f"Must not be below {low}.", high)


class ListingsDetailsSchema(BaseSchema):
    listing_id = ListingRefField(metadata={
        "description": "listing id (940ms65) or an apartments.com listing link"})


class ListingsReviewsSchema(BaseSchema):
    listing_id = ListingRefField(metadata={
        "description": "listing id (xn5dr8m) or an apartments.com listing link"})
    sort = DefaultedChoice(dict(refs.REVIEW_SORTS), load_default=refs.REVIEW_SORTS["most_recent"], metadata={
        "description": f"{_names(refs.REVIEW_SORTS)}"})
    page = PageField(max_page=MAX_REVIEWS_PAGE, metadata={"description": "page number, from 1; 50 reviews a page"})


class ListingsPhotosSchema(BaseSchema):
    listing_id = ListingRefField(metadata={
        "description": "listing id (940ms65) or an apartments.com listing link"})
