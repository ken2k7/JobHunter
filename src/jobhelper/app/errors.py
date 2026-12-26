"""One shape for every error (SPEC.md Section 16). Messages are safe to show Dad."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from jobhelper.app.db.connection import is_disk_full
from jobhelper.shared.exchange import ExchangeError
from jobhelper.shared.logging import log_event
from jobhelper.shared.privacy import PrivacyError


class FieldProblem(BaseModel):
    """Which field to correct. The value itself is never repeated."""

    path: str
    problem: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    retryable: bool
    fields: list[FieldProblem] = []
    # The newest version, when an old one was changed. All other errors are sent without it.
    latest: dict[str, Any] | None = None


class ErrorBody(BaseModel):
    error: ErrorDetail


class ApiError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        retryable: bool = False,
        fields: Sequence[FieldProblem] = (),
        latest: BaseModel | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.detail = ErrorDetail(
            code=code,
            message=message,
            retryable=retryable,
            fields=list(fields),
            latest=latest.model_dump(mode="json") if latest else None,
        )


def error_response(status: int, detail: ErrorDetail) -> JSONResponse:
    unused = {"error": {"latest"}} if detail.latest is None else None
    body = ErrorBody(error=detail).model_dump(mode="json", exclude=unused)
    return JSONResponse(body, status_code=status)


_NOT_SAFE = "Remove your own contact details here. They must stay on this laptop."


def add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def expected(_: Request, error: ApiError) -> JSONResponse:
        return error_response(error.status, error.detail)

    @app.exception_handler(ExchangeError)
    async def exchange(_: Request, error: ExchangeError) -> JSONResponse:
        log_event("exchange_error", code=error.code)
        detail = ErrorDetail(code=error.code, message=f"{error}.", retryable=True)
        return error_response(503, detail)

    @app.exception_handler(PrivacyError)
    async def privacy(_: Request, error: PrivacyError) -> JSONResponse:
        log_event("privacy_guard_stopped", problems=len(error.problems))
        fields = [
            FieldProblem(path=re.sub(r"\[(\d+)\]", r".\1", p.field), problem=p.kind)
            for p in error.problems
        ]
        detail = ErrorDetail(
            code="contact_details_found", message=_NOT_SAFE, retryable=False, fields=fields
        )
        return error_response(422, detail)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        # The input can hold private text, so only the place and the kind of problem go back.
        fields = [
            FieldProblem(path=".".join(str(part) for part in item["loc"][1:]), problem=item["type"])
            for item in error.errors()
        ]
        detail = ErrorDetail(
            code="invalid_input",
            message="Something here isn't filled in correctly. Please check it.",
            retryable=False,
            fields=fields,
        )
        return error_response(422, detail)

    @app.exception_handler(HTTPException)
    async def http(_: Request, error: HTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "not_allowed"}.get(error.status_code, "http_error")
        detail = ErrorDetail(code=code, message="This isn't available.", retryable=False)
        return error_response(error.status_code, detail)

    async def storage(_: Request, error: Exception) -> JSONResponse:
        log_event("storage_error", error=error)
        code, status = "unexpected", 500
        text = "Something went wrong. Your saved work is safe. Please try again."
        if is_disk_full(error):
            code, status = "disk_full", 507
            text = (
                "This laptop has no space left. Delete files that you don't need. Then try again."
            )
        detail = ErrorDetail(code=code, message=text, retryable=True)
        return error_response(status, detail)

    app.add_exception_handler(sqlite3.Error, storage)
    app.add_exception_handler(OSError, storage)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, error: Exception) -> JSONResponse:
        log_event("api_error", error=error)
        detail = ErrorDetail(
            code="unexpected",
            message="Something went wrong. Your saved work is safe. Please try again.",
            retryable=True,
        )
        return error_response(500, detail)
