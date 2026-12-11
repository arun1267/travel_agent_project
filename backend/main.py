"""HTTP entry point for the travel planner."""

from datetime import date
from functools import lru_cache
import math
import os
from time import monotonic
from pathlib import Path
from typing import Annotated, Literal

import anyio
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints, model_validator
from redis.exceptions import RedisError

from travel_response import Attractions, Budget, Day, Flights, Hotels, Restaurants, Results
from trips import router as trips_router
from agent import TravelAgent
from database import account_connection
from auth import chat_session, get_auth_store, limit_api, login, logout, signup
from flight_view import flight_view
from log import RequestTelemetryMiddleware, log_event, request_metrics, track_request
from memory import TravelMemory
from reliability import chat_concurrency
from tools import (
    DestinationNotFound,
    FlightProviderConfigurationError,
    FlightRouteError,
    SearchUnavailable,
    TravelTools,
)


load_dotenv(Path(__file__).with_name(".env"))
chat_slots = anyio.CapacityLimiter(chat_concurrency())
chat_waiting = 0
chat_queue_size = int(os.getenv("TRAVEL_CHAT_QUEUE_SIZE", "64"))
chat_queue_timeout = float(os.getenv("TRAVEL_CHAT_QUEUE_TIMEOUT", "3"))
if chat_queue_size < 0 or not math.isfinite(chat_queue_timeout) or chat_queue_timeout <= 0:
    raise ValueError("Chat queue size must be non-negative and its timeout must be finite and positive")

app = FastAPI(title="TravelBuddy API")
app.include_router(trips_router)

allowed_origins = os.getenv("CORS_ORIGINS") or "http://localhost:5173,http://127.0.0.1:5173"
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in allowed_origins.split(",") if origin.strip()],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Retry-After"],
)

app.add_middleware(RequestTelemetryMiddleware)

app.post("/api/auth/login")(login)
app.post("/api/auth/signup", status_code=201)(signup)
app.post("/api/auth/logout", status_code=204)(logout)


# Return a simple validation error for login or signup and use standard errors elsewhere.
@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, error: RequestValidationError):
    if request.url.path in {"/api/auth/signup", "/api/auth/login"}:
        return JSONResponse(status_code=422, content={"detail": "Check your username and password."})
    return await request_validation_exception_handler(request, error)

City = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class TripDetails(BaseModel):
    source: City
    destination: City
    trip_type: Literal["round", "oneway"]
    travellers: int = Field(strict=True, ge=1, le=9)
    budget: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    start_date: date
    end_date: date | None = None

    # Check that the route and dates make sense for this trip.
    @model_validator(mode="after")
    def validate_trip(self):
        if self.source.casefold() == self.destination.casefold():
            raise ValueError("Origin and destination must be different.")
        if self.start_date < date.today():
            raise ValueError("Departure date must be today or later.")
        if self.trip_type == "round":
            if self.end_date is None or self.end_date < self.start_date:
                raise ValueError("A round trip requires a return date on or after departure.")
        elif self.end_date is not None:
            raise ValueError("A one-way trip cannot include a return date.")
        return self

    # Describe the trip in words for the chat agent.
    def context(self) -> str:
        trip_type = "round trip" if self.trip_type == "round" else "one-way trip"
        context = (
            f"{trip_type} from {self.source} to {self.destination} for "
            f"{self.travellers} travellers, departing {self.start_date.isoformat()}"
        )
        if self.end_date is not None:
            context += f", returning {self.end_date.isoformat()}"
        if self.budget is not None:
            context += f", budget ₹{self.budget:,.2f}"
        return context


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    session_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")] | None = None
    trip: TripDetails | None = None


class ChatResponse(BaseModel):
    session_id: str
    answer: str
    results: Results
    itinerary: list[Day] = Field(default_factory=list)
    notices: list[str]
    budget: Budget | None
    outcome: Literal["success", "partial", "error"]


# Provide the shared agent with travel tools and chat storage.
@lru_cache(maxsize=1)
def get_agent() -> TravelAgent:
    return TravelAgent(tools=get_tools(), memory=TravelMemory(client=get_auth_store()))


# Provide the shared tools used by search requests.
@lru_cache(maxsize=1)
def get_tools() -> TravelTools:
    return TravelTools()


class HotelSearch(BaseModel):
    destination: City
    check_in_date: date
    check_out_date: date
    travellers: int = Field(default=1, strict=True, ge=1, le=9)
    rooms: int = Field(default=1, strict=True, ge=1, le=9)

    # Check that the hotel stay starts today or later and ends after check-in.
    @model_validator(mode="after")
    def validate_dates(self):
        if self.check_in_date < date.today() or self.check_out_date <= self.check_in_date:
            raise ValueError("Check-in must be today or later, and check-out must follow check-in.")
        return self


class RestaurantSearch(BaseModel):
    destination: City
    radius_meters: int = Field(default=5000, ge=500, le=50000)
    limit: int = Field(default=10, ge=1, le=20)


# Run the requested search and handle search errors.
def run_search(method, **kwargs):
    with track_request() as metrics:
        try:
            result = getattr(get_tools(), method)(**kwargs)
        except DestinationNotFound:
            metrics.outcome = "empty"
            return {"destination": kwargs["destination"], method.removeprefix("search_"): [],
                    "notice": "The map search found no matching destination."}
        except FlightProviderConfigurationError as error:
            raise HTTPException(503, str(error)) from error
        except SearchUnavailable as error:
            raise HTTPException(503, "The search provider is temporarily unavailable.") from error
        except FlightRouteError as error:
            log_event("search_rejected", operation=method, error_code="invalid_flight_route")
            raise HTTPException(422, str(error)) from error
        except ValueError as error:
            log_event("search_failed", operation=method, error_code="invalid_provider_response")
            raise HTTPException(502, "The search provider returned data we could not process.") from error
        metrics.outcome = "success"
        return result


# Confirm that the API is running.
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# Check whether the services and settings needed by the API are ready.
@app.get("/ready", responses={503: {"description": "A required check failed"}})
def readiness():
    provider_keys = ("APIFY_TOKEN", "SERPAPI_KEY", "GEOAPIFY_KEY")
    checks = {
        "provider_configuration": all(os.getenv(key, "").strip() for key in provider_keys)
        and bool(os.getenv("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0").strip()),
        "accounts": False,
    }
    try:
        with account_connection() as conn:
            conn.execute("SELECT id FROM users LIMIT 0")
        checks["accounts"] = True
    except HTTPException:
        pass

    if os.getenv("TRAVEL_AUTH_STORE") != "memory":
        try:
            checks["redis"] = bool(get_auth_store().ping())
        except (RedisError, OSError, ValueError):
            checks["redis"] = False

    ready = all(checks.values())
    statuses = {name: "ok" if passed else "unavailable" for name, passed in checks.items()}
    if "redis" not in statuses:
        statuses["redis"] = "skipped_local_mode"
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ready" if ready else "not_ready", "checks": statuses},
        headers={"Cache-Control": "no-store"},
    )


# List available cities from the airport data in alphabetical order.
@app.get("/api/cities")
def cities() -> list[str]:
    airports = get_tools().airports.values()
    return sorted({
        airport["city"].strip()
        for airport in airports
        if airport.get("country") == "IN" and (airport.get("city") or "").strip()
    }, key=str.casefold)


# Search for flights and prepare the results for display.
@app.post("/api/flights", dependencies=[Depends(limit_api)])
def flights(request: TripDetails):
    result = run_search(
        "search_flights", origin=request.source, destination=request.destination,
        departure_date=request.start_date.isoformat(),
        return_date=request.end_date.isoformat() if request.end_date else None,
        trip_type="round_trip" if request.trip_type == "round" else "one_way",
        adults=request.travellers,
    )
    return flight_view(result)


# Find hotels for the requested destination and dates.
@app.post("/api/hotels", dependencies=[Depends(limit_api)])
def hotels(request: HotelSearch):
    return run_search(
        "search_hotels", destination=request.destination,
        check_in_date=request.check_in_date.isoformat(),
        check_out_date=request.check_out_date.isoformat(), adults=request.travellers,
        rooms=request.rooms,
    )


# Find restaurants around the requested destination.
@app.post("/api/restaurants", dependencies=[Depends(limit_api)])
def restaurants(request: RestaurantSearch):
    return run_search("search_restaurants", **request.model_dump())


# Check the chat session and pass the message and trip details to the agent.
@app.post("/api/chat", response_model=ChatResponse, response_model_exclude_unset=True)
async def chat(request: ChatRequest, user: str = Depends(limit_api), client=Depends(get_auth_store)):
    global chat_waiting

    try:
        chat_slots.acquire_nowait()
    except anyio.WouldBlock:
        if chat_waiting >= chat_queue_size:
            raise chat_overloaded("queue_full") from None

        queued_at = monotonic()
        chat_waiting += 1
        try:
            with anyio.fail_after(chat_queue_timeout):
                await chat_slots.acquire()
        except TimeoutError:
            raise chat_overloaded("queue_timeout") from None
        finally:
            chat_waiting -= 1
        log_event("chat_admission", outcome="admitted", queue_wait_ms=round((monotonic() - queued_at) * 1000, 1))

    try:
        return await anyio.to_thread.run_sync(run_chat, request, user, client)
    finally:
        chat_slots.release()


def chat_overloaded(outcome):
    log_event("chat_admission", outcome=outcome)
    return HTTPException(
        status_code=503,
        detail="The travel planner is busy. Please try again shortly.",
        headers={"Retry-After": "1"},
    )


def run_chat(request: ChatRequest, user: str, client):
    session_id = chat_session(client, user, request.session_id)
    # Validate the request before constructing clients or invoking providers.
    try:
        agent = get_agent()
    except Exception as error:
        log_event("agent_initialization_failed", error_type=type(error).__name__)
        return JSONResponse(status_code=503, content={"detail": "The travel planner is temporarily unavailable."})
    message = request.message
    budget_inputs = {}
    if request.trip is not None:
        message = f"Trip details: {request.trip.context()}.\n\nUser request: {message}"
        trip = request.trip
        budget_inputs = {
            "travellers": trip.travellers,
            "nights": (trip.end_date - trip.start_date).days if trip.end_date is not None else None,
            "total_budget": trip.budget,
        }
    # Run the agent with an account-scoped session so follow-ups use the correct history.
    response = agent.chat_with_results(message, f"{user}:{session_id}", budget_inputs=budget_inputs)
    # Validate each search result before sending it back for display in the frontend.
    schemas = {"flights": Flights, "hotels": Hotels, "restaurants": Restaurants, "attractions": Attractions}
    for category, result in response["results"].items():
        if result is None:
            continue
        try:
            public = flight_view(result) if category == "flights" else result
            response["results"][category] = schemas[category].model_validate(public)
        except (ValueError, TypeError, KeyError, AttributeError):
            log_event("search_failed", operation=category, error_code="invalid_provider_response")
            response["results"][category] = None
            notice = f"The {category} results could not be displayed."
            response["notices"].append(notice)
            response["answer"] += "\n\n" + notice
            if response["outcome"] == "success":
                response["outcome"] = "partial"
    metrics = request_metrics.get()
    if metrics is not None:
        metrics.outcome = response["outcome"]
    return {**response, "session_id": session_id}
