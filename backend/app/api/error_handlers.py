from collections.abc import Mapping
from typing import cast
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.types import ExceptionHandler

from backend.app.core.exceptions import ToolNetError
from backend.app.core.logging import get_logger

logger = get_logger(__name__)


def error_response(
    status_code: int,
    code: str,
    message: str,
    request_id: str,
    retryable: bool = False,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        headers={
            **(headers or {}),
            "X-Request-ID": request_id,
        },
        content={
            "success": False,
            "error": {
                "code": code,
                "message": message,
                "retryable": retryable,
                "request_id": request_id,
            },
        },
    )


async def toolnet_error_handler(
    request: Request,
    exc: ToolNetError,
) -> JSONResponse:
    request_id = uuid4().hex

    logger.warning(
        "application_error",
        request_id=request_id,
        error_code=exc.code,
        status_code=exc.status_code,
        retryable=exc.retryable,
    )

    return error_response(
        status_code=exc.status_code,
        code=exc.code,
        message=exc.message,
        request_id=request_id,
        retryable=exc.retryable,
    )


async def validation_error_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    request_id = uuid4().hex

    logger.warning(
        "request_validation_error",
        request_id=request_id,
        error_count=len(exc.errors()),
    )

    return error_response(
        status_code=422,
        code="VALIDATION_ERROR",
        message="Invalid request data",
        request_id=request_id,
    )


async def http_error_handler(
    request: Request,
    exc: HTTPException,
) -> JSONResponse:
    return error_response(
        status_code=exc.status_code,
        code=f"HTTP_{exc.status_code}",
        message="Request could not be completed",
        request_id=uuid4().hex,
        headers=exc.headers,
    )


async def unexpected_error_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    request_id = uuid4().hex

    # Never expose raw exception messages or secrets.
    logger.error(
        "unexpected_error",
        request_id=request_id,
        exception_type=type(exc).__name__,
    )

    return error_response(
        status_code=500,
        code="INTERNAL_ERROR",
        message="An unexpected error occurred",
        request_id=request_id,
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(
        ToolNetError,
        cast(ExceptionHandler, toolnet_error_handler),
    )

    app.add_exception_handler(
        RequestValidationError,
        cast(ExceptionHandler, validation_error_handler),
    )

    app.add_exception_handler(
        HTTPException,
        cast(ExceptionHandler, http_error_handler),
    )

    app.add_exception_handler(
        Exception,
        cast(ExceptionHandler, unexpected_error_handler),
    )
