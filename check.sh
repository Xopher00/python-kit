#!/bin/sh
set -eu
python3 -m venv .venv-check
.venv-check/bin/pip -q install -e '.[testing]'
.venv-check/bin/python -m unittest discover -s tests
.venv-check/bin/pip -q install build
.venv-check/bin/python -m build --outdir dist  # the source package, then the wheel from it
