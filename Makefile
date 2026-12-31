# Phase gates. Usage: make phase-3 | make check-upto N=3 | make check | make handoff N=3
PY ?= .venv/bin/python
N ?= 12

.PHONY: close check check-upto console docs handoff results results-tiny rq3 setup
setup:
	python3.11 -m venv .venv
	$(PY) -m pip install -r requirements.txt

phase-%:
	$(PY) scripts/run_phase.py $*

check-upto:
	$(PY) scripts/run_phase.py $(N) --upto

check:
	$(PY) scripts/run_phase.py 12 --upto

handoff:
	$(PY) scripts/make_handoff.py $(N)

close:
	$(PY) scripts/close_phase.py $(N)

results:
	$(PY) scripts/run_all.py
	PYTHONPATH=src $(PY) -m rotation.analysis

results-tiny:
	$(PY) scripts/run_all.py --tiny

rq3:
	$(PY) scripts/run_rq3.py
	$(PY) scripts/run_rq3.py --base rocket

console:
	$(PY) -m streamlit run app/demo.py --server.address 127.0.0.1 --browser.gatherUsageStats false

docs:
	$(PY) scripts/build_docs.py
	$(PY) scripts/check_docs.py
