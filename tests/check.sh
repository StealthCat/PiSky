#!/bin/sh
# Fast checks that need no web server: syntax, unit tests and shell syntax.
set -eu
cd "$(dirname "$0")/.."
python3 -m py_compile collector/*.py
python3 -m unittest discover -s tests
PYTHONPATH=collector python3 -c 'import timing; assert timing.resolve_name("127.0.0.1") == "localhost"'
for file in web/*.js; do node --check "$file"; done
node --test tests/*.test.js
for file in install.sh tests/check.sh; do sh -n "$file"; done
for file in tests/install-*.sh; do bash -n "$file"; done
