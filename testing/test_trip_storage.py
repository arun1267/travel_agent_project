"""PostgreSQL integration check. Rows created by this test are rolled back."""
from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from dotenv import dotenv_values

from auth import digest
from trips import Plan, owned_cursor, plans, preferences, save_plan, save_preferences


def test_travel_data_is_owned_by_the_authenticated_account(monkeypatch):
    config = dotenv_values(Path(__file__).resolve().parents[1] / "backend" / ".env")
    database_url = (os.getenv("TRAVEL_TEST_DATABASE_URL") or config.get("TRAVEL_TEST_DATABASE_URL")
                    or config.get("DATABASE_URL"))
    if not database_url:
        pytest.skip("Set TRAVEL_TEST_DATABASE_URL or configure DATABASE_URL in backend/.env")
    with psycopg.connect(database_url, connect_timeout=10) as connection:
        with connection.transaction(force_rollback=True):
            monkeypatch.setattr("trips.account_connection", lambda: nullcontext(connection))
            names = [uuid4().hex for _ in range(2)]
            for name in names:
                connection.execute(
                    "INSERT INTO users (username,password_salt,password_hash) VALUES (%s,'test','test')",
                    (name,),
                )
            with contextmanager(owned_cursor)(digest(names[0])) as alice, contextmanager(owned_cursor)(digest(names[1])) as bob:
                plan_id = save_plan(Plan(destination="Goa", itinerary={"days": 3}), alice)["id"]
                assert plans(alice)[0]["id"] == plan_id
                assert plans(bob) == []
                save_preferences({"currency": "INR"}, alice)
                assert preferences(alice) == {"currency": "INR"}
                assert preferences(bob) == {}
