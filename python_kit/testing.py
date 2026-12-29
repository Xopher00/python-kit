"""A throwaway Postgres with the repo's schema, for tests."""

import os
import unittest


def postgres(schema=None, image="postgres:18-alpine", role=None):
    """Start one; returns its owner connection URL. Skips without Docker,
    except in CI, where a failure to start must fail. The schema is
    applied twice, as every deploy applies it again; `role`, when
    named, is made able to log in with its own name as password."""
    try:
        from testcontainers.community.postgres import PostgresContainer
    except ImportError:
        if os.environ.get("CI"):
            raise
        raise unittest.SkipTest("no testcontainers")
    try:
        server = PostgresContainer(image, driver=None)
        server.start()
    except Exception as error:  # noqa: BLE001 - no Docker here
        if os.environ.get("CI"):
            raise
        raise unittest.SkipTest(f"no Docker: {type(error).__name__}")
    unittest.addModuleCleanup(server.stop)
    url = server.get_connection_url()
    if schema:
        import psycopg
        with psycopg.connect(url, autocommit=True) as conn:
            for _ in range(2):
                conn.execute(open(schema).read())
            if role:
                conn.execute(
                    f"ALTER ROLE {role} LOGIN PASSWORD '{role}'")
    return url


def set_env(test, **values):
    old = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    test.addCleanup(lambda: [os.environ.pop(k, None) if v is None
                             else os.environ.__setitem__(k, v)
                             for k, v in old.items()])
