.PHONY: install infra migrate seed setup stand api actions pdp guardrail snapshot smoke trace scenarios reset lint bench eval gate hooks

-include .env
export

G ?=
T ?=
S ?=
B ?=
E ?=
STAND_PORT ?= 8100
BACKEND_PORT ?= 8000
ACTIONS_PORT ?= 8220
PDP_PORT ?= 9100
GUARDRAIL_PORT ?= 8300

install:
	python -m pip install -r requirements.txt

infra:
	docker compose -p hr-assistant up -d --wait

migrate:
	python -m core.db migrate

seed:
	python -m core.seed

setup: install migrate seed

stand:
	uvicorn --factory stand:build_app --host 127.0.0.1 --port $(STAND_PORT) --log-level warning

api:
	uvicorn app.main:app --host 127.0.0.1 --port $(BACKEND_PORT) --log-level warning

actions:
	uvicorn --factory actions.server:build_app --host 127.0.0.1 --port $(ACTIONS_PORT) --log-level warning

pdp:
	uvicorn --factory pdp.service:build_app --host 127.0.0.1 --port $(PDP_PORT) --log-level warning

guardrail:
	uvicorn --factory guardrail.service:build_app --host 127.0.0.1 --port $(GUARDRAIL_PORT) --log-level warning

snapshot:
	python -m kb.build_snapshot

smoke:
	PYTHONPATH=. python tests/smoke.py $(G)

scenarios:
	PYTHONPATH=. python scripts/run_scenarios.py $(S)

trace:
	PYTHONPATH=. python scripts/trace.py $(T)

reset:
	curl -s -X POST http://127.0.0.1:$(STAND_PORT)/mock/admin/reset

lint:
	ruff check .
	ruff format --check .

bench:
	python -m bench.bench $(B)

eval:
	PYTHONPATH=. python -m evals.run $(E)

gate:
	PYTHONPATH=. python -m evals.run --label gate --gate

hooks:
	install -m 755 scripts/pre-push .git/hooks/pre-push
