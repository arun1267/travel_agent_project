"""Typed model output and public travel results."""
from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, StringConstraints
from typing import Annotated

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class Day(BaseModel):
    day: int = Field(ge=1)
    activities: list[Text] = Field(min_length=1)


class Description(BaseModel):
    name: Text
    description: Text


class ModelReply(BaseModel):
    answer: Text
    itinerary: list[Day]
    attractions: list[Description]


class ProviderRecord(BaseModel):
    # Preserve provider metadata already exposed by the search API.
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)


class Segment(ProviderRecord):
    airline: str | None = None
    flight_number: str | None = None
    origin: str | None = Field(default=None, alias="from")
    to: str | None = None
    departure_time: str | None = None
    arrival_time: str | None = None
    airline_website: str | None = None


class Option(ProviderRecord):
    price: NonNegativeFloat | None = None
    id: int | None = None
    outbound_id: int | None = None
    total_duration_minutes: int | None = None
    segments: list[Segment] = Field(default_factory=list)
    airline_logo: str | None = None
    booking_link: str | None = None
    search_link: str | None = None


class Leg(ProviderRecord):
    source: str
    destination: str
    date: str
    fare_type: str
    options: list[Option]


class Flights(ProviderRecord):
    destination: str
    currency: Currency
    outbound: Leg
    return_leg: Leg | None = Field(alias="return")
    warnings: list[str] = Field(default_factory=list)


class Place(ProviderRecord):
    name: str | None = None
    address: str | None = None
    website: str | None = None
    maps_link: str | None = None
    opening_hours: str | None = None
    image_url: str | None = None


class Attraction(Place):
    name: Text
    description: str | None = None


class Hotel(Place):
    currency: Currency = "INR"
    nightly_price: NonNegativeFloat | None = None
    total_price: NonNegativeFloat | None = None
    overall_rating: float | None = None
    reviews: int | None = None
    property_website: str | None = None
    link: str | None = None
    search_link: str | None = None


class Hotels(ProviderRecord):
    destination: str
    hotels: list[Hotel]


class Restaurants(ProviderRecord):
    destination: str
    restaurants: list[Place]


class Attractions(ProviderRecord):
    destination: str
    attractions: list[Attraction]


class Results(BaseModel):
    flights: Flights | None = None
    hotels: Hotels | None = None
    restaurants: Restaurants | None = None
    attractions: Attractions | None = None


class Cost(ProviderRecord):
    total: NonNegativeFloat | None
    per_adult: NonNegativeFloat | None = None
    per_day: NonNegativeFloat | None = None
    per_person_per_day: NonNegativeFloat | None = None
    name: str | None = None
    label: str | None = None


class Budget(ProviderRecord):
    currency: Currency = "INR"
    travellers: int | None = None
    nights: int | None = None
    rooms: int | None = None
    travel_days: int | None = None
    flight: Cost | None = None
    hotel: Cost | None = None
    food: Cost | None = None
    local_transport: Cost | None = None
    other: Cost | None = None
    total_estimated: NonNegativeFloat | None = None
    remaining_budget: float | None = None
    stated_budget: NonNegativeFloat | None = None
    within_budget: bool | None = None
    missing_costs: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
