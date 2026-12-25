"""HTTP calls with time and size limits, repeated only when safe."""

import time

import httpx
from tenacity import Retrying, retry_if_exception, stop_after_delay, wait_exponential

REPEATABLE = {"GET", "PUT", "DELETE"}
MAX_BYTES = 2_000_000


class HttpError(Exception):
    def __init__(self, method, url, status, body=""):
        super().__init__(f"{method} {url}: HTTP {status} {body[:200]}")
        self.status = status


def _redact(text, secrets):
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


class Client:
    """One origin's client. `secrets` never appear in an error."""

    def __init__(self, base_url="", headers=None, secrets=(),
                 connect=5.0, read=30.0, total=60.0, max_bytes=MAX_BYTES,
                 transport=None):
        self.base_url = base_url.rstrip("/")
        self.headers = headers or {}
        self.secrets = tuple(secrets)
        self.timeout = httpx.Timeout(connect=connect, read=read,
                                     write=read, pool=connect)
        self.total = total
        self.max_bytes = max_bytes
        self._client = httpx.Client(timeout=self.timeout, trust_env=False,
                                    transport=transport)

    def request(self, method, path, json=None, headers=None):
        method = method.upper()
        url = self.base_url + path if path.startswith("/") else path
        deadline = time.monotonic() + self.total

        def attempt():
            wait = max(0.1, deadline - time.monotonic())
            try:
                with self._client.stream(
                        method, url, json=json,
                        headers={**self.headers, **(headers or {})},
                        timeout=httpx.Timeout(wait, connect=min(
                            self.timeout.connect, wait))) as reply:
                    body = b""
                    for chunk in reply.iter_bytes():
                        body += chunk
                        if len(body) > self.max_bytes:
                            raise HttpError(method, url, reply.status_code,
                                            "answer too large")
                    text = body.decode("utf-8", "replace")
                    if reply.status_code == 429 or reply.status_code >= 500:
                        error = HttpError(method, url, reply.status_code,
                                          _redact(text, self.secrets))
                        error.retry_after = reply.headers.get("retry-after")
                        raise error
                    if reply.status_code >= 400:
                        raise HttpError(method, url, reply.status_code,
                                        _redact(text, self.secrets))
                    return reply.status_code, text
            except httpx.ConnectError:
                raise  # the call did not begin: safe to repeat any method
            except httpx.RequestError as error:
                if method in REPEATABLE:
                    raise
                raise HttpError(method, url, 0,
                                _redact(type(error).__name__, self.secrets))

        def repeatable(error):
            if isinstance(error, httpx.ConnectError):
                return True
            if isinstance(error, HttpError) and (
                    error.status == 429 or error.status >= 500):
                return method in REPEATABLE
            return isinstance(error, httpx.RequestError) and method in REPEATABLE

        def wait(retry_state):
            error = retry_state.outcome.exception()
            after = getattr(error, "retry_after", None)
            try:
                return min(float(after), max(0.0, deadline - time.monotonic()))
            except (TypeError, ValueError):
                return wait_exponential(multiplier=0.5, max=8)(retry_state)

        return Retrying(retry=retry_if_exception(repeatable),
                        stop=stop_after_delay(self.total), wait=wait,
                        reraise=True)(attempt)

    def json(self, method, path, json=None, headers=None):
        import json as _json
        _status, text = self.request(method, path, json=json, headers=headers)
        return _json.loads(text) if text else None
