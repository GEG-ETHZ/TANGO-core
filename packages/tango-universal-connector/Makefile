# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
.DEFAULT_GOAL := help
.PHONY: help setup fmt lint typecheck test check demo

help: ## List the targets
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

setup: ## Install the environment: TANGO-core from the sibling checkout, RAFT (needs GitHub access)
	uv sync

fmt: ## Check the formatting
	uv run ruff format --check .

lint: ## Lint
	uv run ruff check .

typecheck: ## Type-check sources and tests (mypy strict)
	uv run mypy

test: ## Run the tests, TANGO-core's own conformance and lifecycle tests included
	uv run pytest

check: fmt lint typecheck test ## Format check, lint, type check, tests

demo: ## Run TANGO's RAFT example in process and over HTTP, and compare (real RAFT, ~5 min)
	uv run python demo/run_raft_demo.py --years 3
