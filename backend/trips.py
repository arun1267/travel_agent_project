"""Persistent, account-scoped travel data."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from auth import current_user
from database import account_connection

router = APIRouter(prefix="/api/me")


# Resolve the signed-in user to a database account and provide its ID with a cursor.
def owned_cursor(identity=Depends(current_user)):
    with account_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        # Existing Redis tokens identify the account by its SHA-256 username digest.
        cur.execute("SELECT id FROM users WHERE encode(sha256(convert_to(username,'UTF8')),'hex')=%s", (identity,))
        account = cur.fetchone()
        if account is None:
            raise HTTPException(401, "Sign in again.")
        yield cur, account["id"]


class Plan(BaseModel):
    destination: str = Field(min_length=1, max_length=256)
    itinerary: dict[str, Any]


# Save an itinerary for the signed-in user and return the new plan ID.
@router.post("/plans", status_code=201)
def save_plan(plan: Plan, account=Depends(owned_cursor)):
    cur, owner = account
    cur.execute("INSERT INTO travel_plans (user_id,destination,itinerary) VALUES (%s,%s,%s) RETURNING id",
                (owner, plan.destination, Jsonb(plan.itinerary)))
    return cur.fetchone()


# List the signed-in user's saved plans with the newest first.
@router.get("/plans")
def plans(account=Depends(owned_cursor)):
    cur, owner = account
    cur.execute("SELECT id,destination,itinerary,created_at FROM travel_plans WHERE user_id=%s ORDER BY id DESC", (owner,))
    return cur.fetchall()


# Load the signed-in user's saved preferences, defaulting to an empty object.
@router.get("/preferences")
def preferences(account=Depends(owned_cursor)):
    cur, owner = account
    cur.execute("SELECT preferences FROM user_preferences WHERE user_id=%s", (owner,))
    row = cur.fetchone()
    return row["preferences"] if row else {}


# Insert or replace the signed-in user's saved preferences.
@router.put("/preferences")
def save_preferences(values: dict[str, Any], account=Depends(owned_cursor)):
    cur, owner = account
    cur.execute("INSERT INTO user_preferences (user_id,preferences) VALUES (%s,%s) "
                "ON CONFLICT (user_id) DO UPDATE SET preferences=excluded.preferences", (owner, Jsonb(values)))
    return values
