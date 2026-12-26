"""A FastAPI app whose answers are JSON, never cached, without docs."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import JSONResponse

log = logging.getLogger(__name__)


class Refusal(Exception):
    """`reason` is the code callers match on; `detail` says why, no secrets."""

    def __init__(self, status, reason, detail=None):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.status, self.reason, self.detail = status, reason, detail

    def payload(self):
        body = {"error": self.reason}
        if self.detail:
            body["detail"] = self.detail
        return body


def _answer(status, payload):
    return JSONResponse(status_code=status, content=payload,
                        headers={"cache-control": "no-store"})


def _log_unexpected(error):
    frame = error.__traceback__
    while frame and frame.tb_next:
        frame = frame.tb_next
    place = (f"{frame.tb_frame.f_code.co_filename}:{frame.tb_lineno}"
             if frame else "?")
    log.error("unhandled %s at %s", type(error).__name__, place)


def make_app(title="service"):
    app = FastAPI(title=title, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(Refusal)
    async def refused(_request: Request, error: Refusal):
        return _answer(error.status, error.payload())

    @app.exception_handler(RequestValidationError)
    async def bad_body(_request: Request, error: RequestValidationError):
        fields = [".".join(str(p) for p in e["loc"] if p != "body")
                  for e in error.errors()]
        return _answer(400, {"error": "bad_request", "fields": fields})

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, error: StarletteHTTPException):
        return _answer(error.status_code, {"error": "not_found"
                       if error.status_code == 404 else "http_error"})

    @app.exception_handler(Exception)
    async def unexpected(_request: Request, error: Exception):
        return _answer(500, {"error": type(error).__name__})

    @app.middleware("http")
    async def no_store_and_errors_only_named(request, call_next):
        """An error that leaves the app is logged by the server with its
        message, which could quote a secret. So none leaves it. It is logged
        here, because a service may replace the handler that answers."""
        try:
            reply = await call_next(request)
        except Exception as error:  # noqa: BLE001
            _log_unexpected(error)
            reply = await app.exception_handlers[Exception](request, error)
        reply.headers["cache-control"] = "no-store"
        return reply

    return app
