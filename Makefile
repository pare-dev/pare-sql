.PHONY: lint test dogfood check

UV ?= uv run

lint:
	$(UV) ruff check .
	$(UV) mypy src

test:
	$(UV) pytest -v --cov=pare_sql --cov-branch --cov-fail-under=100 --cov-report=term-missing

dogfood:
	$(UV) pare-py check --fail-on-warn src tests
	$(UV) pare-sql check --fail-on-warn tests/fixtures/sql

check: lint test dogfood
