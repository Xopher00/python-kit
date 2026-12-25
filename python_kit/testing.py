"""A throwaway Postgres with the repo's schema, for tests."""

import os
import unittest


def postgres(schema=None, image="postgres:18-alpine"):
    """Start one; returns its owner connection URL. Skips without Docker."""
    try:
        from testcontainers.postgres import PostgresContainer
    except ImportError:
        raise unittest.SkipTest("no testcontainers")
    try:
        server = PostgresContainer(image, driver=None)
        server.start()
    except Exception as error:  # noqa: BLE001 - no Docker here
        raise unittest.SkipTest(f"no Docker: {type(error).__name__}")
    unittest.addModuleCleanup(server.stop)
    url = server.get_connection_url()
    if schema:
        import psycopg
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(open(schema).read())
    return url


def set_env(test, **values):
    old = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    test.addCleanup(lambda: [os.environ.pop(k, None) if v is None
                             else os.environ.__setitem__(k, v)
                             for k, v in old.items()])
