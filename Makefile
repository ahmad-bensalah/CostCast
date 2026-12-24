# CostCast. Everything runs in .venv or in the "costcast" Compose project / "costcast" Kind cluster.
PY      ?= .venv/bin/python
CC      := $(PY) -m costcast
COMPOSE := docker compose -p costcast
CLUSTER := costcast

.PHONY: setup data build backtest run demo reset-demo test lint up down k8s k8s-down tofu clean

setup:            ## create .venv with uv
	uv sync --all-extras

data:             ## synthetic bronze data (seed from config.toml)
	$(CC) generate

build:            ## dbt build: silver, gold, tests
	$(CC) build

backtest:         ## rolling-origin backtest, 5 models x 90 series (about 10 min on 8 cores)
	$(CC) backtest

run:              ## the whole pipeline; writes reports/metrics.json
	$(CC) run

demo:             ## inject a forgotten GPU VM, detect it, explain it, alert
	$(CC) demo
	@echo "remove the demo rows with: make reset-demo"

reset-demo:
	$(CC) reset-demo

test:
	$(PY) -m pytest -q

lint:
	$(PY) -m ruff check src tests && $(PY) -m ruff format --check src tests

up:               ## Postgres + pipeline (CI-sized config) + API + Grafana + Prometheus + Alertmanager
	$(COMPOSE) up -d --build
	@echo "API http://localhost:8010/docs  Grafana http://localhost:3010  Prometheus http://localhost:9095  Alertmanager http://localhost:9096"

down:             ## stop the stack and delete its volumes
	$(COMPOSE) down -v --remove-orphans

k8s:              ## Kind cluster + OpenCost + labelled demo workloads, then export the allocation
	bash k8s/up.sh

k8s-down:
	kind delete cluster --name $(CLUSTER)

tofu:             ## validate, test and plan the tagging module offline (mock provider)
	cd infra && tofu init -backend=false -input=false && tofu validate && tofu test
	cd infra/modules/site && tofu init -backend=false -input=false && tofu test

clean: down k8s-down
	rm -rf data-ci reports-ci dbt/target dbt/logs
