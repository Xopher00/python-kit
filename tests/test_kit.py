import os
import unittest
from unittest import mock

import httpx
from fastapi.testclient import TestClient
from pydantic import BaseModel

from python_kit.app import Refusal, make_app
from python_kit.db import Database
from python_kit.http import Client, HttpError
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

    def test_secret_not_in_error_and_size_limit(self):
        def handler(request):
            return httpx.Response(400, text="token abc123 refused")
        with self.assertRaises(HttpError) as caught:
            client(handler, secrets=["abc123"]).request("GET", "/x")
        self.assertNotIn("abc123", str(caught.exception))
        big = client(lambda r: httpx.Response(200, text="x" * 100), max_bytes=10)
        with self.assertRaises(HttpError):
            big.request("GET", "/x")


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
        self.client = TestClient(app, raise_server_exceptions=False)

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
        reply = self.client.get("/boom")
        self.assertEqual((reply.status_code, reply.json()),
                         (500, {"error": "ValueError"}))
        self.assertEqual(self.client.get("/docs").status_code, 404)


class SkickaCardTest(unittest.TestCase):
    def test_card_set_inside_route_reaches_endpoint(self):
        seen = {}
        app = make_app()
        @app.get("/providers")
        def providers():
            with present_card("card-1"):
                with mock.patch.dict(os.environ,
                                     {"SKICKA_URL": "https://mail.example.test"}):
                    skicka = SkickaClient()
                    skicka._http._client = httpx.Client(
                        transport=httpx.MockTransport(
                            lambda r: seen.update(r.headers) or
                            httpx.Response(200, json={"providers": []})))
                    return {"providers": skicka.providers()}
        reply = TestClient(app).get("/providers")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(seen.get("x-skicka-oidc-token"), "card-1")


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
