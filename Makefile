.PHONY: help setup test test-ha live-api coverage coverage-html format format-check lint typecheck check hassfest hacs docker kpi release-guard clean clean-all

PYTHON ?= .venv/bin/python
VENV_BIN := $(dir $(PYTHON))
HA_PYTHON ?= .venv-ha/bin/python
BASE_PYTHON ?= $(shell command -v python3.14 2>/dev/null || uv python find 3.14 2>/dev/null || echo python3.14)
# Override with ghcr.io/hacs/action@sha256:<digest> to pin the local validator image.
HACS_ACTION_IMAGE ?= ghcr.io/hacs/action:main
RELEASE_GUARD_ARGS ?= --help

test:
	$(PYTHON) -m pytest -q

coverage:
	rm -f .coverage .coverage.unit* .coverage.ha*
	$(PYTHON) -m coverage run --data-file=.coverage.unit --branch --source=custom_components/osservaprezzi_carburanti -m pytest -q
	$(HA_PYTHON) -m coverage run --parallel-mode --data-file=.coverage.ha --branch --source=custom_components/osservaprezzi_carburanti -m pytest tests/ha -n auto -o asyncio_mode=auto -q
	$(PYTHON) -m coverage combine .coverage.unit* .coverage.ha*
	$(PYTHON) -m coverage report --fail-under=90 --show-missing

coverage-html: coverage
	$(PYTHON) -m coverage html

help:
	@printf '%s\n' \
		'setup          Create test environments and install dependencies (uses uv when available)' \
		'check          Run lint, type checking, and combined test coverage' \
		'lint           Run Ruff lint/format, codespell, and actionlint' \
		'format         Format Python code' \
		'format-check   Check Python formatting' \
		'typecheck      Run type checking against Home Assistant' \
		'test           Run unit tests' \
		'test-ha        Run Home Assistant contract tests in parallel' \
		'live-api       Run live MIMIT API and CSV contract tests' \
		'coverage       Run unit and HA tests with combined coverage' \
		'coverage-html  Generate the combined HTML report in htmlcov/' \
		'hassfest       Run Home Assistant integration validation' \
		'hacs           Validate the remote GitHub ref with HACS' \
		'docker         Run live Home Assistant Docker regression harness' \
		'kpi            Compare release performance and correctness' \
		'release-guard  Validate a release (pass options with RELEASE_GUARD_ARGS)' \
		'clean          Remove local coverage artifacts' \
		'clean-all      Also remove test, lint, and Python bytecode caches'

setup:
	@if command -v uv >/dev/null 2>&1; then \
		test -x .venv/bin/python || uv venv --python 3.14 .venv; \
		uv pip install --python .venv/bin/python -r requirements-test.txt; \
		test -x .venv-ha/bin/python || uv venv --python 3.14 .venv-ha; \
		uv pip install --python .venv-ha/bin/python -r requirements-ha-test.txt; \
	else \
		if [ ! -x .venv/bin/python ] || [ ! -x .venv-ha/bin/python ]; then \
			command -v $(BASE_PYTHON) >/dev/null 2>&1 || { echo 'Missing $(BASE_PYTHON); install it or set BASE_PYTHON to an available Python executable.' >&2; exit 1; }; \
		fi; \
		test -x .venv/bin/python || $(BASE_PYTHON) -m venv .venv; \
		.venv/bin/python -m pip install -r requirements-test.txt; \
		test -x .venv-ha/bin/python || $(BASE_PYTHON) -m venv .venv-ha; \
		.venv-ha/bin/python -m pip install -r requirements-ha-test.txt; \
	fi

test-ha:
	$(HA_PYTHON) -m pytest tests/ha -n auto -o asyncio_mode=auto -q

live-api:
	OSSERVAPREZZI_LIVE_API=1 $(PYTHON) -m pytest tests/unit/test_live_api_contract.py -q

format:
	$(PYTHON) -m ruff format .

format-check:
	$(PYTHON) -m ruff format --check .

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .
	$(VENV_BIN)codespell
	$(VENV_BIN)actionlint

typecheck:
	$(HA_PYTHON) -m mypy

check: lint typecheck coverage

hassfest:
	docker run --rm -v "$(CURDIR):/github/workspace" ghcr.io/home-assistant/hassfest

hacs:
	@validation_token="$$(gh auth token)"; \
	repository="$$(gh repo view --json nameWithOwner --jq .nameWithOwner)"; \
	ref="$$(git branch --show-current)"; \
	echo "HACS validates the remote GitHub ref $$repository@$$ref; unpushed changes are not visible."; \
	docker run --rm -v "$(CURDIR):/github/workspace" \
		-e GITHUB_WORKSPACE=/github/workspace \
		-e INPUT_GITHUB_TOKEN="$$validation_token" \
		-e INPUT_CATEGORY=integration \
		-e INPUT_REPOSITORY="$$repository" \
		-e INPUT_COMMENT=false \
		-e REPOSITORY_REF="$$ref" \
		"$(HACS_ACTION_IMAGE)"

docker:
	$(PYTHON) scripts/ha_docker_regression.py

# Resolve the preceding stable release by default; override KPI_BASELINE when needed.
KPI_BASELINE ?= previous-stable
KPI_ARGS ?=
kpi:
	$(PYTHON) scripts/benchmark_release.py --baseline $(KPI_BASELINE) $(KPI_ARGS)

release-guard:
	$(PYTHON) scripts/release_guard.py $(RELEASE_GUARD_ARGS)

clean:
	rm -rf .coverage .coverage.* coverage-unit coverage-ha htmlcov

clean-all: clean
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	find custom_components scripts tests -type d -name __pycache__ -prune -exec rm -rf {} +
