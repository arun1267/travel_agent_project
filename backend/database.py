from contextlib import contextmanager
import json
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from fastapi import HTTPException


# Open a PostgreSQL connection for account data and report database errors as HTTP 503.
@contextmanager
def account_connection():
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10) as conn:
            yield conn
    except (KeyError, psycopg.Error) as error:
        raise HTTPException(503, "Account database unavailable.") from error


# Create the database tables and import eligible accounts from the legacy JSON file.
def migrate():
    folder = Path(__file__).resolve().parent
    load_dotenv(folder / ".env")
    source = Path(os.getenv("TRAVEL_ACCOUNTS_FILE") or folder / "login.json")
    records = json.loads(source.read_text(encoding="utf-8")) if source.exists() else {}
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10) as conn:
        conn.execute((folder / "schema.sql").read_text(encoding="utf-8-sig"))
        for username, (salt, password_hash) in records.items():
            if len(bytes.fromhex(salt)) != 16 or len(bytes.fromhex(password_hash)) != 64:
                raise ValueError("Invalid legacy password record")
            conn.execute(
                "INSERT INTO users (username, password_salt, password_hash) VALUES (%s,%s,%s) "
                "ON CONFLICT (username) DO NOTHING", (username, salt, password_hash)
            )
            saved = conn.execute(
                "SELECT password_salt, password_hash FROM users WHERE username=%s", (username,)
            ).fetchone()
            if saved != (salt, password_hash):
                raise ValueError("Existing database credentials conflict with a legacy account")
    print(f"Schema applied and {len(records)} legacy accounts verified.")


if __name__ == "__main__":
    migrate()
