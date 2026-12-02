"""
Seed a test user into the throw-away test database and print a valid JWT token.
Used by Playwright e2e tests to simulate an authenticated session.

The script only runs against the temporary database of a Playwright run
(see web-ui/playwright.config.js); it refuses to touch any other database.

Usage (from auth.spec.js, which sets the environment):
    python web-ui/e2e/seed_test_user.py
    # prints the JWT token to stdout
"""
import sys
import os
import asyncio
import json
import sqlite3

if os.environ.get("REFCHECKER_E2E") != "1" or not os.environ.get("REFCHECKER_DATA_DIR"):
    sys.exit(
        "seed_test_user.py writes a test user into the database and therefore only runs "
        "inside a Playwright run, against its temporary database "
        "(REFCHECKER_E2E=1 and REFCHECKER_DATA_DIR must be set)."
    )

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# Load .env (values already set in the environment, such as the test data
# directory, are kept)
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), '.env'))
except ImportError:
    pass

from backend.database import db
from backend.auth import create_access_token


async def _seed_user():
    return await db.create_or_update_user(
        provider="github",
        provider_id="test-playwright-user-12345",
        email="playwright@test.local",
        name="Playwright Test User",
        avatar_url=None,
    )


async def main():
    try:
        await db.init_db()
    except sqlite3.OperationalError:
        # Another worker was creating the tables at the same moment.
        await db.init_db()
    try:
        user_id = await _seed_user()
    except sqlite3.IntegrityError:
        # Several browser workers seed the same user at once; the one that
        # lost the race finds the user on the second attempt.
        user_id = await _seed_user()
    token = create_access_token(user_id, "playwright@test.local", "Playwright Test User")
    # Print JSON so Playwright can parse it
    print(json.dumps({"user_id": user_id, "token": token}))


if __name__ == "__main__":
    asyncio.run(main())
