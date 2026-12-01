from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.core.error_handlers import (
    register_error_handlers,
)
from backend.app.core.exceptions import (
    LiveRequestsDisabledError,
    ProviderTimeoutError,
)


app = FastAPI(debug=False)
register_error_handlers(app)


@app.get("/test/disabled")
def disabled():
    raise LiveRequestsDisabledError()


@app.get("/test/timeout")
def timeout():
    raise ProviderTimeoutError()


@app.get("/test/validation")
def validation(limit: int):
    return {"limit": limit}


@app.get("/test/unexpected")
def unexpected():
    raise RuntimeError("SECRET_TEST_VALUE")


client = TestClient(
    app,
    raise_server_exceptions=False,
)


def test_live_requests_disabled():
    response = client.get("/test/disabled")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == (
        "LIVE_REQUESTS_DISABLED"
    )


def test_provider_timeout():
    response = client.get("/test/timeout")

    assert response.status_code == 504
    assert response.json()["error"]["retryable"] is True


def test_validation_error():
    response = client.get(
        "/test/validation?limit=invalid"
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == (
        "VALIDATION_ERROR"
    )


def test_sensitive_data_not_exposed():
    response = client.get("/test/unexpected")

    assert response.status_code == 500
    assert "SECRET_TEST_VALUE" not in response.text
    assert response.json()["error"]["code"] == (
        "INTERNAL_ERROR"
    )


def test_request_id():
    response = client.get("/test/disabled")

    assert response.headers["X-Request-ID"] == (
        response.json()["error"]["request_id"]
    )
