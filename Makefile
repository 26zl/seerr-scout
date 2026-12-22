.PHONY: help setup check lint types test audit image

help: ## Show the targets
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

setup: ## Install the project and its tools into .venv
	uv sync --locked

check: lint types test ## Everything CI runs on a pull request, but the image

lint:
	uv run ruff check
	uv run ruff format --check

types:
	uv run mypy

test: ## Run the tests with coverage
	uv run coverage erase
	uv run coverage run -m pytest
	uv run coverage combine --quiet
	uv run coverage report

audit: ## Known vulnerabilities in the locked dependencies, and the workflows
	uv export --locked --no-dev --no-emit-project --quiet | uvx pip-audit@2.10.1 --disable-pip --require-hashes -r /dev/stdin
	uvx zizmor@1.33.1 .github

image: ## Build the container image
	docker build -t seerr-scout .
