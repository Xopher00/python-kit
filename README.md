# python-kit

Shared parts for Python services on FastAPI: HTTP calls with limits and
safe repeats, Postgres through one pool, JSON errors, pass records,
typed settings, a mailbox-endpoint client, and test helpers.

## Install

The branch `release` always holds the newest release. Put its address in
`requirements.txt`; no version is named:

```text
python-kit @ https://github.com/Xopher00/python-kit/archive/refs/heads/release.tar.gz
```

The address never changes, so tell the installer not to reuse an old copy:

```sh
uv pip install --refresh-package python-kit -r requirements.txt
pip install --no-cache-dir -r requirements.txt
```

In a script for `uv run`, add this to its header:

```text
# [tool.uv]
# reinstall-package = ["python-kit"]
```

Run your own tests in every build, before the deploy: they decide
whether a new release goes live.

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
| `python_kit.http` | `Client`: a time limit for each phase and the whole call, a size limit, repeats only GET, PUT and DELETE (or a call that never began), `Retry-After` honoured, named secrets never in an error; `reply()` also gives the answer's headers; `data=`/`files=` send a multipart upload |
| `python_kit.db` | `Database(variable)`: one pool, a connection checked before use, `cursor()` is one transaction |
| `python_kit.app` | `make_app()`: JSON answers, `no-store`, a bad body is a 400 naming the field and never repeating it, `Refusal(status, reason, detail)` becomes its status, any other error is logged by type and place, never with its message, and the caller gets only its type, no docs pages |
| `python_kit.runs` | `Runs(db)`: start and finish of a pass in a `runs` table |
| `python_kit.config` | `Settings`: typed settings; a missing one stops the start |
| `python_kit.skicka` | Mailbox-endpoint client; address from `SKICKA_URL`, the caller's card set per request inside the route with `present_card` |
| `python_kit.testing` | A throwaway Postgres with the repo's schema (`pip install python-kit[testing]`) |

## Release

Raise `version` in `pyproject.toml`, commit, and push the tag
`v<version>`. The release workflow checks, attaches the wheel to a
numbered release, and puts the package on the branch `release`. A
service gets it at its next deploy.

A change that would break callers must not go to `release`. It gets a
branch `release-2`, and a service moves there on purpose. The workflow
has to learn that branch first.
