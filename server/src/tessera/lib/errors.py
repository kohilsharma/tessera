"""Error responses in the reference's shapes: `{"error": str}`, plus `errorCode` where a route has it."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from tessera.lib.encoding import JSONResponse


class ApiError(Exception):
    """Raise from a route for a 4xx the reference answers with `{error}` (and `errorCode`)."""

    def __init__(self, status_code: int, message: str, error_code: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.error_code = error_code


def mark_error_code(scope: Scope, code: str) -> None:
    """Names the failure in the `request.completed` log line."""
    scope.setdefault("state", {})["error_code"] = code


def validation_message(exc: RequestValidationError) -> str:
    # Routes with message text the frontend shows raise ApiError(422, ...) with the reference's wording instead.
    first = exc.errors()[0]
    where = ".".join(str(part) for part in first["loc"] if part != "body")
    return f"{where}: {first['msg']}" if where else first["msg"]


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        body: dict[str, str] = {"error": exc.message}
        if exc.error_code:
            body["errorCode"] = exc.error_code
            mark_error_code(request.scope, exc.error_code)
        return JSONResponse(body, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError):
        return JSONResponse({"error": validation_message(exc)}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, exc: StarletteHTTPException):
        # No 405: a path that exists under another method answers like an unknown one (founder decision, D14).
        if exc.status_code in (404, 405):
            return JSONResponse({"error": "Not found"}, status_code=404)
        return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code)
