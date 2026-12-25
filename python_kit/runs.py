"""Pass records in a runs table: id, loop, phase, started_at,
finished_at, outcome, action, usable_count, detail."""

import json


class Runs:
    def __init__(self, db):
        self.db = db

    def start(self, loop):
        with self.db.cursor() as cur:
            cur.execute(
                "INSERT INTO runs (loop, phase) VALUES (%s, 'start') RETURNING id",
                (loop,))
            return cur.fetchone()["id"]

    def finish(self, run_id, outcome, action=None, usable_count=None, detail=None):
        with self.db.cursor() as cur:
            cur.execute(
                """UPDATE runs SET finished_at = now(), outcome = %s,
                   phase = 'done', action = %s, usable_count = %s, detail = %s
                   WHERE id = %s""",
                (outcome, action, usable_count,
                 json.dumps(detail, default=str) if detail is not None else None,
                 run_id))
