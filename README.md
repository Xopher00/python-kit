# python-kit

Shared parts for Python services on FastAPI: HTTP calls with limits and
safe repeats, Postgres through one pool, JSON errors, pass records,
typed settings, a mailbox-endpoint client, and test helpers.

## Install

Each release has a built package. Name the exact version:

```text
python-kit @ https://github.com/Xopher00/python-kit/releases/download/v0.1.3/python_kit-0.1.3-py3-none-any.whl
```

## Use

```python
from python_kit.app import Refusal, make_app
from python_kit.db import Database

app = make_app()
db = Database("DATABASE_URL")  # the only variable read; no fallbacks

@app.get("/count")
def count():
    with db.cursor() as cur:  # one transaction
        cur.execute("SELECT count(*) AS n FROM things")
        return cur.fetchone()
```

| Module | What it does |
|---|---|
| `python_kit.http` | `Client`: a time limit for each phase and the whole call, a size limit, repeats only GET, PUT and DELETE (or a call that never began), `Retry-After` honoured, named secrets never in an error; `reply()` also gives the answer's headers |
| `python_kit.db` | `Database(variable)`: one pool, a connection checked before use, `cursor()` is one transaction |
| `python_kit.app` | `make_app()`: JSON answers, `no-store`, a bad body is a 400 naming the field and never repeating it, `Refusal(status, reason, detail)` becomes its status, any other error is logged and the caller gets only its type, no docs pages |
| `python_kit.runs` | `Runs(db)`: start and finish of a pass in a `runs` table |
| `python_kit.config` | `Settings`: typed settings; a missing one stops the start |
| `python_kit.skicka` | Mailbox-endpoint client; address from `SKICKA_URL`, the caller's card set per request inside the route with `present_card` |
| `python_kit.testing` | A throwaway Postgres with the repo's schema (`pip install python-kit[testing]`) |

## Release

Raise `version` in `pyproject.toml`, commit, and push the tag
`v<version>`. The release workflow checks, builds and attaches the wheel.
