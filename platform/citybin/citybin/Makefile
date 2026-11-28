.PHONY: install test lint security run demo sim backup up down
PY ?= python3

install:        ## dev dependencies
	$(PY) -m pip install -r requirements-dev.txt
test:           ## unit and integration tests
	$(PY) -m pytest
lint:
	ruff check .
security:       ## static security scan + known-vulnerable dependencies
	bandit -q -r citybin manage.py tools -c pyproject.toml
	pip-audit -r requirements.txt
run:            ## dev server on :8000
	$(PY) -m flask --app "citybin:create_app" run -p 8000
demo:           ## sample city + demo accounts
	$(PY) manage.py seed-demo
sim:            ## fake bins that send signed readings (add ARGS="--speed 20 --attack")
	$(PY) tools/fleet_simulator.py $(ARGS)
backup:
	$(PY) manage.py backup backup-$$(date +%F).bak.enc
up:
	docker compose up -d --build
down:
	docker compose down
