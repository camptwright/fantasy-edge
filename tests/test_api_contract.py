"""Every API operation, generated from the OpenAPI schema: no 500s, and responses match the schema.

Needs Postgres at TEST_DATABASE_URL with migrations applied (CI provides one); skipped otherwise.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import schemathesis
from hypothesis import HealthCheck, settings
from schemathesis.specs.openapi.checks import response_schema_conformance
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.responses import JSONResponse

# Test-only token, set before settings load; the API refuses every request without one
TOKEN = "contract-test-token"
os.environ["FANTASY_API_TOKEN"] = TOKEN

from src.api.main import app  # noqa: E402
from src.db.client import get_db  # noqa: E402
from tests.conftest import TEST_DB_URL  # noqa: E402


def _db_reachable() -> bool:
    async def ping() -> None:
        engine = create_async_engine(TEST_DB_URL, poolclass=NullPool)
        try:
            async with engine.connect():
                pass
        finally:
            await engine.dispose()

    try:
        asyncio.run(asyncio.wait_for(ping(), 3))
    except Exception:  # noqa: BLE001 - any failure means "no database here"
        return False
    return True


pytestmark = pytest.mark.skipif(not _db_reachable(), reason="needs Postgres at TEST_DATABASE_URL")


@asynccontextmanager
async def _no_lifespan(_app):
    yield


async def _test_db() -> AsyncIterator[AsyncSession]:
    # NullPool: each request may run on a different event loop under the test client
    engine = create_async_engine(TEST_DB_URL, poolclass=NullPool)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


app.router.lifespan_context = _no_lifespan
app.dependency_overrides[get_db] = _test_db
# The app serves no schema (it's internet-facing); expose it to the test client only
app.add_route("/openapi.json", lambda _request: JSONResponse(app.openapi()))

schema = schemathesis.openapi.from_asgi("/openapi.json", app)


@schema.parametrize()
@settings(max_examples=10, deadline=None, suppress_health_check=list(HealthCheck))
def test_api_contract(case):
    response = case.call(headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code != 500, response.text[:500]
    # Business-rule rejections ("Unknown game") are 422s with a string detail, not the
    # validation-error list FastAPI documents for 422, so only other statuses are checked
    if response.status_code != 422:
        case.validate_response(response, checks=[response_schema_conformance])
