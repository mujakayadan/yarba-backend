"""Tests for API middleware."""

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from api.middleware.error_handler import add_error_handler_middleware
from api.middleware.logging import add_logging_middleware
from api.middleware.rate_limit import RATE_LIMIT_STORE, add_rate_limit_middleware
from core.exceptions.base import InternalServerException


def test_error_handler_middleware():
    app = FastAPI()

    @app.get("/test-error")
    async def test_error():
        raise ValueError("Test error")

    add_error_handler_middleware(app, debug=True)
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/test-error")

    assert response.status_code == 500
    body = response.json()
    assert body["status"] == "error"
    assert body["message"] == "An unexpected error occurred"
    assert body["error_code"] == "internal_server_error"
    assert "details" not in body
    assert "Test error" not in response.text


def test_error_handler_hides_internal_app_exception_details():
    app = FastAPI()

    @app.get("/test-app-error")
    async def test_app_error():
        raise InternalServerException(message="database password was exposed")

    add_error_handler_middleware(app, debug=True)
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/test-app-error")

    assert response.status_code == 500
    assert response.json()["message"] == "An unexpected error occurred"
    assert "database password was exposed" not in response.text


def test_error_handler_sanitizes_5xx_http_exceptions():
    app = FastAPI()

    @app.get("/test-http-500")
    async def test_http_500():
        raise HTTPException(
            status_code=500,
            detail="litellm.JSONSchemaValidationError: raw schema leaked",
        )

    @app.get("/test-http-503")
    async def test_http_503():
        raise HTTPException(status_code=503, detail="Fernet key env var missing")

    @app.get("/test-http-400")
    async def test_http_400():
        raise HTTPException(status_code=400, detail="Job description is required.")

    add_error_handler_middleware(app, debug=True)
    client = TestClient(app, raise_server_exceptions=False)

    r500 = client.get("/test-http-500")
    assert r500.status_code == 500
    assert (
        r500.json()["detail"]
        == "An unexpected server error occurred. Please try again."
    )
    assert "litellm" not in r500.text

    r503 = client.get("/test-http-503")
    assert r503.status_code == 503
    assert (
        r503.json()["detail"]
        == "Service is temporarily unavailable. Please try again shortly."
    )
    assert "Fernet" not in r503.text

    r400 = client.get("/test-http-400")
    assert r400.status_code == 400
    assert r400.json()["detail"] == "Job description is required."


def test_logging_middleware():
    app = FastAPI()
    add_logging_middleware(app, log_request_body=False, log_response_body=False)

    @app.get("/test-logging")
    async def test_logging():
        return {"message": "Test logging"}

    client = TestClient(app)
    response = client.get("/test-logging")

    assert response.status_code == 200
    assert response.json() == {"message": "Test logging"}


def test_rate_limit_middleware():
    RATE_LIMIT_STORE.clear()
    app = FastAPI()
    add_rate_limit_middleware(app, rate_limit=2, window=60, route_specific_limits={})

    @app.get("/test-rate-limit")
    async def test_rate_limit():
        return {"message": "Test rate limit"}

    client = TestClient(app)
    response1 = client.get("/test-rate-limit")
    response2 = client.get("/test-rate-limit")
    response3 = client.get("/test-rate-limit")

    assert response1.status_code == 200
    assert response2.status_code == 200
    assert response3.status_code == 429
    assert "Rate limit exceeded" in response3.text


def test_middleware_order():
    app = FastAPI()
    execution_order = []

    class TestMiddleware1(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            execution_order.append("middleware1_before")
            response = await call_next(request)
            execution_order.append("middleware1_after")
            return response

    class TestMiddleware2(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            execution_order.append("middleware2_before")
            response = await call_next(request)
            execution_order.append("middleware2_after")
            return response

    app.add_middleware(TestMiddleware1)
    app.add_middleware(TestMiddleware2)

    @app.get("/test-order")
    async def test_order():
        execution_order.append("endpoint")
        return {"message": "Test order"}

    client = TestClient(app)
    response = client.get("/test-order")

    assert response.status_code == 200
    assert execution_order == [
        "middleware2_before",
        "middleware1_before",
        "endpoint",
        "middleware1_after",
        "middleware2_after",
    ]
