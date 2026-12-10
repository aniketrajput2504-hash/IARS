from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
    register_exception_handlers,
)
from app.core.middleware import RequestContextMiddleware
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient


async def test_unified_error_envelope_and_request_id() -> None:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    @app.get("/not-found")
    async def raise_not_found() -> None:
        raise NotFoundError("Interview missing", code="INTERVIEW_NOT_FOUND")

    @app.get("/conflict")
    async def raise_conflict() -> None:
        raise ConflictError("Duplicate email", code="EMAIL_ALREADY_EXISTS")

    @app.get("/unauth")
    async def raise_unauth() -> None:
        raise UnauthorizedError("Invalid token", code="TOKEN_INVALID")

    @app.get("/forbidden")
    async def raise_forbidden() -> None:
        raise ForbiddenError("Denied", code="INSUFFICIENT_ROLE")

    @app.get("/bad")
    async def raise_bad() -> None:
        raise BadRequestError("Bad extension", code="INVALID_FILE_TYPE")

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        cases = [
            ("/not-found", 404, "INTERVIEW_NOT_FOUND"),
            ("/conflict", 409, "EMAIL_ALREADY_EXISTS"),
            ("/unauth", 401, "TOKEN_INVALID"),
            ("/forbidden", 403, "INSUFFICIENT_ROLE"),
            ("/bad", 400, "INVALID_FILE_TYPE"),
        ]
        for path, expected_status, expected_code in cases:
            resp = await client.get(path, headers={"X-Request-ID": "req_test_123"})
            assert resp.status_code == expected_status
            assert resp.headers["X-Request-ID"] == "req_test_123"
            body = resp.json()
            assert body["error"]["code"] == expected_code
            assert body["error"]["request_id"] == "req_test_123"
            assert "timestamp" in body["error"]
