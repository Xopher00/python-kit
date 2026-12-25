"""Postgres through one pool. The service names its own variable."""

import os
import threading
from contextlib import contextmanager


class Database:
    """`variable` is the only environment variable read; no fallbacks,
    because the others a platform provisions may carry owner rights."""

    def __init__(self, variable="DATABASE_URL", min_size=1, max_size=4,
                 max_idle=120.0):
        self.variable = variable
        self.min_size, self.max_size, self.max_idle = min_size, max_size, max_idle
        self._pool = None
        self._lock = threading.Lock()

    def url(self, env=None):
        env = os.environ if env is None else env
        value = env.get(self.variable)
        if not value:
            raise RuntimeError(f"{self.variable} is not set")
        return value

    def pool(self):
        with self._lock:
            return self._pool_locked()

    def _pool_locked(self):
        if self._pool is None:
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool
            self._pool = ConnectionPool(
                self.url(), min_size=self.min_size, max_size=self.max_size,
                max_idle=self.max_idle, open=True,
                check=ConnectionPool.check_connection,
                kwargs={"row_factory": dict_row, "connect_timeout": 10,
                        "prepare_threshold": None})
        return self._pool

    @contextmanager
    def connection(self):
        with self.pool().connection() as conn:
            with conn.transaction():
                yield conn

    @contextmanager
    def cursor(self):
        """One transaction; commits on success, rolls back on error."""
        with self.connection() as conn:
            with conn.cursor() as cur:
                yield cur
