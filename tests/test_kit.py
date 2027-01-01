import os
import time
import unittest
from email.utils import formatdate
from unittest import mock

from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel

from python_kit.app import Refusal, make_app
from python_kit.db import Database
from python_kit.http import Client, HttpError, httpx
from python_kit.skicka import SkickaClient, present_card


def client(handler, **kw):
    return Client("https://example.test", transport=httpx.MockTransport(handler),
                  total=5, **kw)


class HttpTest(unittest.TestCase):
    def test_get_repeats_on_500_post_does_not(self):
        calls = []
        def handler(request):
            calls.append(request.method)
            return httpx.Response(500, text="boom")
        with self.assertRaises(HttpError):
            client(handler).request("POST", "/x")
        self.assertEqual(calls, ["POST"])
        calls.clear()
        with self.assertRaises(HttpError):
            client(handler).request("GET", "/x")
        self.assertGreater(len(calls), 1)

    def test_reply_gives_a_redirect_with_its_target_unfollowed(self):
        calls = []
        def handler(request):
            calls.append(str(request.url))
            return httpx.Response(302, headers={"Location": "/y"})
        status, _body, headers = client(handler).reply("GET", "/x")
        self.assertEqual((status, headers["location"], len(calls)),
                         (302, "/y", 1))

    def test_secret_not_in_error_and_size_limit(self):
        def handler(request):
            return httpx.Response(400, text="token abc123 refused")
        with self.assertRaises(HttpError) as caught:
            client(handler, secrets=["abc123"]).request("GET", "/x")
        self.assertNotIn("abc123", str(caught.exception))
        big = client(lambda r: httpx.Response(200, text="x" * 100), max_bytes=10)
        with self.assertRaises(HttpError):
            big.request("GET", "/x")

    def test_stream_gives_each_piece_as_it_arrives(self):
        events, seen = [], {}

        class Body(httpx.SyncByteStream):
            def __iter__(self):
                for piece in (b"one", b"two"):
                    events.append(("sent", piece))
                    yield piece

            def close(self):
                events.append("closed")

        def handler(request):
            seen["encoding"] = request.headers["accept-encoding"]
            return httpx.Response(200, stream=Body())
        status, pieces = client(handler).stream("POST", "/x", json={})
        self.assertEqual((status, events), (200, []))
        self.assertEqual(next(pieces), b"one")
        self.assertEqual(events, [("sent", b"one")])
        pieces.close()
        self.assertEqual(events, [("sent", b"one"), "closed"])
        self.assertEqual(seen["encoding"], "identity")

    def test_stream_refusals_and_failures_are_http_errors(self):
        calls = []
        def refusing(request):
            calls.append(request.method)
            return httpx.Response(503, text="token abc123 refused")
        with self.assertRaises(HttpError) as caught:
            client(refusing, secrets=["abc123"]).stream("GET", "/x")
        self.assertEqual((caught.exception.status, caught.exception.body),
                         (503, "token *** refused"))
        self.assertEqual(len(calls), 1)
        with self.assertRaises(HttpError) as caught:
            client(lambda r: httpx.Response(302)).stream("GET", "/x")
        self.assertEqual(caught.exception.status, 302)

        def unreachable(request):
            raise httpx.ConnectError("no")
        with self.assertRaises(HttpError) as caught:
            client(unreachable).stream("GET", "/x")
        self.assertEqual(caught.exception.status, 0)

        class Broken(httpx.SyncByteStream):
            def __iter__(self):
                yield b"one"
                raise httpx.ReadTimeout("slow")
        _status, pieces = client(
            lambda r: httpx.Response(200, stream=Broken())).stream("GET", "/x")
        self.assertEqual(next(pieces), b"one")
        with self.assertRaises(HttpError):
            next(pieces)

    def test_multipart_upload_sends_fields_and_file(self):
        seen = {}
        def handler(request):
            seen["type"] = request.headers["content-type"]
            seen["body"] = request.content
            return httpx.Response(201, json={"id": "a1"})
        status, body = client(
            handler, headers={"Content-Type": "application/json"}).request(
                "POST", "/avatars",
                data={"displayName": "Marco", "imageProcessing": "auto"},
                files={"imageFile": ("marco.webp", b"RIFFfake",
                                     "image/webp")})
        self.assertEqual(status, 201)
        self.assertIn('"a1"', body)
        self.assertTrue(seen["type"].startswith("multipart/form-data;"))
        for part in (b"Marco", b"imageProcessing", b"marco.webp",
                     b"RIFFfake", b"image/webp"):
            self.assertIn(part, seen["body"])


class AppTest(unittest.TestCase):
    def setUp(self):
        app = make_app()
        class Body(BaseModel):
            count: int
        @app.post("/count")
        def count(body: Body):
            return {"count": body.count}
        @app.get("/refuse")
        def refuse():
            raise Refusal(409, "busy", "try later")
        @app.get("/boom")
        def boom():
            raise ValueError("secret detail")
        # An error that leaves the app is raised in the test.
        self.client = TestClient(app)

    def test_bad_body_names_field_never_repeats_it(self):
        reply = self.client.post("/count", json={"count": "hunter2"})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("count", reply.json()["fields"])
        self.assertNotIn("hunter2", reply.text)
        self.assertEqual(reply.headers["cache-control"], "no-store")

    def test_refusal_and_unexpected(self):
        reply = self.client.get("/refuse")
        self.assertEqual((reply.status_code, reply.json()),
                         (409, {"error": "busy", "detail": "try later"}))
        with self.assertLogs() as logged:
            reply = self.client.get("/boom")
        self.assertEqual((reply.status_code, reply.json()),
                         (500, {"error": "ValueError"}))
        self.assertIn("unhandled ValueError at ", str(logged.output))
        self.assertNotIn("secret detail", str(logged.output))
        self.assertEqual(self.client.get("/docs").status_code, 404)

    def test_unexpected_is_logged_when_the_service_answers_itself(self):
        @self.client.app.exception_handler(Exception)
        async def own(_request, _error):
            return JSONResponse({"error": "provider error"}, 502)
        with self.assertLogs("python_kit.app") as logged:
            reply = self.client.get("/boom")
        self.assertEqual((reply.status_code, reply.json()),
                         (502, {"error": "provider error"}))
        self.assertEqual(len(logged.output), 1)
        self.assertIn("unhandled ValueError at ", logged.output[0])
        self.assertNotIn("secret detail", logged.output[0])


class SkickaCardTest(unittest.TestCase):
    def test_card_set_inside_route_reaches_endpoint(self):
        seen = {}
        app = make_app()
        @app.get("/domains")
        def domains():
            with present_card("card-1"):
                with mock.patch.dict(os.environ,
                                     {"SKICKA_URL": "https://mail.example.test"}):
                    skicka = SkickaClient()
                    skicka._http._client = httpx.Client(
                        transport=httpx.MockTransport(
                            lambda r: seen.update(r.headers) or
                            httpx.Response(200, json={"domains": []})))
                    return {"domains": skicka.domains()}
        reply = TestClient(app).get("/domains")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(seen.get("x-skicka-oidc-token"), "card-1")


class SkickaDomainTest(unittest.TestCase):
    def skicka(self, seen):
        with mock.patch.dict(os.environ,
                             {"SKICKA_URL": "https://mail.example.test"}):
            skicka = SkickaClient()
        def handler(request):
            seen.append((request.method, request.url.path,
                         request.url.query.decode(),
                         request.content.decode()))
            if request.url.path == "/domains":
                return httpx.Response(200, json={"domains": ["a.example"]})
            return httpx.Response(200, json={
                "id": "1", "address": "x@a.example", "provider": "p",
                "domain":"a.example", "credentials": {}})
        skicka._http._client = httpx.Client(
            transport=httpx.MockTransport(handler))
        return skicka

    def test_domains_is_the_merged_catalogue(self):
        seen = []
        self.assertEqual(self.skicka(seen).domains(), ["a.example"])
        self.assertEqual(seen[0][1:3], ("/domains", ""))

    def test_create_pins_domain_or_nothing(self):
        seen = []
        skicka = self.skicka(seen)
        skicka.create_mailbox(domain="a.example")
        skicka.create_mailbox()
        self.assertIn('"domain":"a.example"', seen[0][3])
        self.assertNotIn("provider", seen[0][3])
        self.assertEqual(seen[1][3], "{}")


class DatabaseTest(unittest.TestCase):
    def test_no_fallback_variable(self):
        db = Database("DATABASE_URL")
        with mock.patch.dict(os.environ, {"POSTGRES_URL": "postgres://x"},
                             clear=True):
            with self.assertRaises(RuntimeError):
                db.url()


class PostgresTest(unittest.TestCase):
    def test_cursor_transaction_and_runs(self):
        from python_kit.runs import Runs
        from python_kit.testing import postgres
        url = postgres()
        with mock.patch.dict(os.environ, {"DATABASE_URL": url}):
            db = Database()
            with db.cursor() as cur:
                cur.execute("""CREATE TABLE runs (id serial PRIMARY KEY,
                    loop text, phase text, started_at timestamptz DEFAULT now(),
                    finished_at timestamptz, outcome text, action text,
                    usable_count int, detail jsonb)""")
            runs = Runs(db)
            run_id = runs.start("pass")
            runs.finish(run_id, "ok", action="none", usable_count=3)
            with db.cursor() as cur:
                cur.execute("SELECT outcome, usable_count FROM runs WHERE id=%s",
                            (run_id,))
                self.assertEqual(cur.fetchone(),
                                 {"outcome": "ok", "usable_count": 3})
            with self.assertRaises(RuntimeError):
                with db.cursor() as cur:
                    cur.execute("INSERT INTO runs (loop) VALUES ('x')")
                    raise RuntimeError("roll back")
            with db.cursor() as cur:
                cur.execute("SELECT count(*) AS n FROM runs WHERE loop='x'")
                self.assertEqual(cur.fetchone()["n"], 0)


if __name__ == "__main__":
    unittest.main()


class Fix011Test(unittest.TestCase):
    def test_deadline_checked_for_every_piece(self):
        import time as _time
        def handler(request):
            def pieces():
                for _ in range(6):
                    _time.sleep(0.3)
                    yield b"x"
            return httpx.Response(200, content=pieces())
        slow = Client("https://example.test",
                      transport=httpx.MockTransport(handler), total=1)
        with self.assertRaises(HttpError):
            slow.request("GET", "/x")

    def test_secret_in_address_cleaned(self):
        def handler(request):
            return httpx.Response(400, text="no")
        with self.assertRaises(HttpError) as caught:
            client(handler, secrets=["SECRET"]).request(
                "GET", "/inboxes?token=" + "SECRET")
        self.assertNotIn("SECRET", str(caught.exception))

    def test_lost_connection_is_http_error(self):
        def handler(request):
            raise httpx.ConnectError("down", request=request)
        with self.assertRaises(HttpError) as caught:
            client(handler).request("POST", "/x")
        self.assertEqual(caught.exception.status, 0)

    def test_read_limit_respected(self):
        seen = {}
        def handler(request):
            seen["timeout"] = request.extensions.get("timeout")
            return httpx.Response(200, text="ok")
        Client("https://example.test", transport=httpx.MockTransport(handler),
               read=3, total=60).request("GET", "/x")
        self.assertLessEqual(seen["timeout"]["read"], 3)

    def test_error_carries_body_headers_and_status_call(self):
        def handler(request):
            return httpx.Response(409, text="busy", headers={"x-why": "later"})
        with self.assertRaises(HttpError) as caught:
            client(handler).request("GET", "/x")
        self.assertEqual(caught.exception.body, "busy")
        self.assertEqual(caught.exception.headers.get("x-why"), "later")
        status, body = client(handler).status("GET", "/x")
        self.assertEqual((status, body), (409, "busy"))


class Fix012Test(unittest.TestCase):
    def test_too_large_raises_and_is_not_repeated(self):
        calls = []
        def handler(request):
            calls.append(1)
            return httpx.Response(200, text="x" * 100)
        big = client(handler, max_bytes=10)
        with self.assertRaises(HttpError):
            big.status("GET", "/x")
        self.assertEqual(len(calls), 1)


class RetryTest(unittest.TestCase):
    def calls_until_error(self, answer, method="GET", total=2):
        calls = []
        def handler(request):
            calls.append(1)
            return answer(request)
        limited = Client("https://example.test", total=total,
                         transport=httpx.MockTransport(handler))
        with self.assertRaises(HttpError):
            limited.request(method, "/x")
        return len(calls)

    def test_post_repeats_when_no_connection_was_made(self):
        for kind in (httpx.ConnectTimeout, httpx.PoolTimeout):
            def fail(request):
                raise kind("x", request=request)
            self.assertGreater(self.calls_until_error(fail, "POST"), 1, kind)

    def test_wait_that_would_pass_total_is_not_started(self):
        for after in ("60", formatdate(time.time() + 60, usegmt=True)):
            started = time.monotonic()
            calls = self.calls_until_error(lambda r: httpx.Response(
                429, headers={"retry-after": after}))
            self.assertEqual(calls, 1, after)
            self.assertLess(time.monotonic() - started, 1, after)

    def test_unusable_retry_after_falls_back_to_backoff(self):
        for after in ("-1", "nan", "soon"):
            calls = self.calls_until_error(lambda r: httpx.Response(
                429, headers={"retry-after": after}))
            self.assertGreater(calls, 1, after)
