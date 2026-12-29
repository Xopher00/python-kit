"""HTTP calls with time and size limits, repeated only when safe."""

import math
import time
from email.utils import parsedate_to_datetime

import httpx2 as httpx  # services take `httpx` from here: keep this name
from tenacity import Retrying, retry_if_exception, stop_before_delay, wait_exponential

REPEATABLE = {"GET", "PUT", "DELETE"}
MAX_BYTES = 2_000_000


class HttpError(Exception):
    def __init__(self, method, url, status, body="", headers=None):
        super().__init__(f"{method} {url}: HTTP {status} {body[:200]}")
        self.status, self.body = status, body
        self.headers = headers or {}


def _redact(text, secrets):
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


def _retry_after(value):
    """The seconds a `Retry-After` header asks for, as a number or a
    date; None when it names no usable wait."""
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except ValueError:
            return None
    return seconds if 0 <= seconds < math.inf else None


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

    def request(self, method, path, json=None, headers=None,
                data=None, files=None):
        """(status, body); an error status raises `HttpError`.

        `data` and `files` are httpx's form fields and file uploads;
        together they send a multipart body."""
        return self.reply(method, path, json=json, headers=headers,
                          data=data, files=files)[:2]

    def reply(self, method, path, json=None, headers=None,
              data=None, files=None):
        """`request`, with the answer's headers. A redirect is not
        followed: it is an answer whose `location` header names the
        target."""
        method = method.upper()
        url = self.base_url + path if path.startswith("/") else path
        deadline = time.monotonic() + self.total

        def attempt():
            wait = max(0.1, deadline - time.monotonic())
            shown = _redact(url, self.secrets)
            try:
                sent = {**self.headers, **(headers or {})}
                if files is not None:
                    # httpx sets the multipart content type, boundary
                    # included; a configured one would break the body.
                    sent = {k: v for k, v in sent.items()
                            if k.lower() != "content-type"}
                with self._client.stream(
                        method, url, json=json, data=data, files=files,
                        headers=sent,
                        timeout=httpx.Timeout(
                            min(self.timeout.read, wait),
                            connect=min(self.timeout.connect, wait))) as reply:
                    body = b""
                    for chunk in reply.iter_bytes():
                        if time.monotonic() > deadline:
                            raise HttpError(method, shown, 0, "too slow")
                        body += chunk
                        if len(body) > self.max_bytes:
                            failure = HttpError(method, shown, 0,
                                                "answer too large")
                            failure.final = True
                            raise failure
                    text = body.decode("utf-8", "replace")
                    if reply.status_code == 429 or reply.status_code >= 500:
                        error = HttpError(method, shown, reply.status_code,
                                          _redact(text, self.secrets),
                                          dict(reply.headers))
                        error.retry_after = reply.headers.get("retry-after")
                        raise error
                    if reply.status_code >= 400:
                        raise HttpError(method, shown, reply.status_code,
                                        _redact(text, self.secrets),
                                        dict(reply.headers))
                    return reply.status_code, text, dict(reply.headers)
            except (httpx.ConnectError, httpx.ConnectTimeout,
                    httpx.PoolTimeout) as error:
                # The call did not begin: safe to repeat any method.
                failure = HttpError(method, shown, 0, type(error).__name__)
                failure.did_not_begin = True
                raise failure
            except httpx.RequestError as error:
                raise HttpError(method, shown, 0, type(error).__name__)

        def repeatable(error):
            if isinstance(error, HttpError) and getattr(
                    error, "did_not_begin", False):
                return True
            if isinstance(error, HttpError) and (
                    error.status == 429 or error.status >= 500):
                return method in REPEATABLE
            return (isinstance(error, HttpError) and error.status == 0
                    and not getattr(error, "final", False)
                    and method in REPEATABLE)

        def wait(retry_state):
            error = retry_state.outcome.exception()
            after = _retry_after(getattr(error, "retry_after", None))
            if after is None:
                return wait_exponential(multiplier=0.5, max=8)(retry_state)
            return after

        return Retrying(retry=retry_if_exception(repeatable),
                        stop=stop_before_delay(self.total), wait=wait,
                        reraise=True)(attempt)

    def json(self, method, path, json=None, headers=None,
             data=None, files=None):
        import json as _json
        _status, text = self.request(method, path, json=json,
                                     headers=headers, data=data,
                                     files=files)
        return _json.loads(text) if text else None


    def status(self, method, path, json=None, headers=None,
               data=None, files=None):
        """(status, body) for any answer; transport failure still raises."""
        try:
            return self.request(method, path, json=json, headers=headers,
                                data=data, files=files)
        except HttpError as error:
            if error.status == 0:
                raise
            return error.status, error.body
