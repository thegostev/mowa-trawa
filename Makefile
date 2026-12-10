PY := .venv/bin/python
PYTEST := $(PY) -m pytest

.PHONY: check lint type test live setup

# The gate before every commit. Offline only.
check: lint type test

lint:
	.venv/bin/ruff check .

type:
	.venv/bin/mypy

test:
	$(PYTEST) tests -q -m 'not live'

# Hits Ollama Cloud: needs OLLAMA_API_KEY and network.
live:
	$(PYTEST) tests -m live -v

setup:
	/opt/homebrew/bin/python3.12 -m venv .venv
	.venv/bin/pip install -e ".[dev]"
	git config core.hooksPath .githooks

# Install the committed git hooks only (no venv work).
hooks:
	git config core.hooksPath .githooks

.PHONY: hooks
