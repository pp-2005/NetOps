PYTHON ?= python3

.PHONY: install render preflight up down test test-live backup clean

install:
	$(PYTHON) -m pip install -e ".[dev]"

render:
	$(PYTHON) -m netops render

preflight:
	$(PYTHON) -m netops preflight

up:
	$(PYTHON) -m netops deploy

down:
	$(PYTHON) -m netops destroy

test:
	$(PYTHON) -m pytest -q -m "not live"

test-live:
	RUN_LIVE=1 $(PYTHON) -m pytest -q -m live -s

backup:
	$(PYTHON) -m netops backup

clean:
	rm -rf build .pytest_cache
