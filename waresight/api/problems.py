"""RFC 9457 ``application/problem+json`` errors."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_BASE = "https://waresight.local/problems"

_TITLES = {
    400: ("bad_request", "Bad request"),
    401: ("authentication_required", "Not signed in"),
    403: ("forbidden", "Forbidden"),
    404: ("not_found", "Not found"),
    409: ("conflict", "Conflict"),
    412: ("precondition_failed", "Precondition failed"),
    413: ("payload_too_large", "Upload too large"),
    415: ("unsupported_media_type", "Unsupported media type"),
    422: ("validation_error", "Validation error"),
    429: ("rate_limited", "Rate limited"),
    503: ("model_unavailable", "Model server unavailable"),
}


class Problem(Exception):
    def __init__(self, status: int, detail: str, *, code: str | None = None,
                 title: str | None = None, type_: str | None = None,
                 errors: list[dict[str, str]] | None = None):
        default_code, default_title = _TITLES.get(status, ("error", "Error"))
        self.status = status
        self.detail = detail
        self.code = code or default_code
        self.title = title or default_title
        self.type = type_ or f"{PROBLEM_BASE}/{self.code}"
        self.errors = errors
        super().__init__(detail)


def problem_payload(status: int, detail: str, *, code: str | None = None,
                    title: str | None = None, type_: str | None = None,
                    errors: list[dict[str, str]] | None = None) -> dict[str, Any]:
    default_code, default_title = _TITLES.get(status, ("error", "Error"))
    code = code or default_code
    body: dict[str, Any] = {
        "type": type_ or f"{PROBLEM_BASE}/{code}",
        "title": title or default_title,
        "status": status,
        "detail": detail,
        "code": code,
    }
    if errors:
        body["errors"] = errors
    return body


def problem_response(status: int, detail: str, **kw) -> JSONResponse:
    return JSONResponse(problem_payload(status, detail, **kw), status_code=status,
                        media_type="application/problem+json")


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def _problem(_: Request, exc: Problem):
        return JSONResponse(
            problem_payload(exc.status, exc.detail, code=exc.code, title=exc.title,
                            type_=exc.type, errors=exc.errors),
            status_code=exc.status, media_type="application/problem+json")

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else "Request failed"
        return problem_response(exc.status_code, detail)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        errors = []
        for e in exc.errors():
            field = ".".join(str(p) for p in e.get("loc", []) if p != "body")
            errors.append({"field": field or "body", "message": e.get("msg", "invalid")})
        return problem_response(422, "The request body or query is invalid.", errors=errors)
