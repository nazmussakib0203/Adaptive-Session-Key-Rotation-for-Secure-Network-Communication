# Run sheet: reproducing the results on the two VMs

This sheet starts when both VMs exist and can reach each other (`docs/DEPLOY_VM.md`, sections 1 to 3).
Every block says where it runs: **gw** (Ubuntu, 192.168.56.10), **attacker** (Kali, 192.168.56.20) or
**both**. All commands run from `~/netsec`. Tick the boxes as you go.

Two things to know first:

- The VM agents do not produce the research answers. They check that the real gateway takes the same decisions
  as the simulator, and they measure what one rotation costs. RQ1 to RQ3 come from the simulator grid.
- Long jobs print a progress line to stderr, for example
  `[1/4 main, 2 workers] 1240/3600 runs (34%)  41/min  30:00 in, ~57:00 left`.
  In a terminal it redraws in place. In a log file it adds a line every 30 seconds.

## What the run overwrites

`results/` is in the repository, so git is your reference copy. Delete these before regenerating, and compare
afterwards.

| Folder or file | Written by |
|---|---|
| `results/main.csv`, `controls.csv`, `sensitivity.csv`, `induce.csv` | `scripts/run_all.py` (`make results`) |
| `results/tables/`, `results/figures/` | `python -m rotation.analysis` (`make results`) |
| `results/rq3/`, `results/rq3_rocket/` | `scripts/run_rq3.py` (`make rq3`) |
| `results/tiny/` | `make results-tiny` (not in git) |
| `results/testbed/` | new: the VM measurements and scenario files |
| `configs/rq3_chosen.json`, `configs/rq3_rocket_chosen.json` | rewritten by the RQ3 tune stage. Do not delete. They must come out unchanged. |
| `configs/calibration.yaml` | only the `measured` block, only in step 10 |

## 0. Get the code (both, NAT still on)

```
git clone https://github.com/<account>/<repository>.git netsec && cd netsec
git checkout -b vm-run
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -r requirements.txt
git log -1 --oneline
```

- [ ] Same commit on both VMs.
- [ ] `docs/final` is not in the repository yet, so four documentation tests skip themselves in `make check`.
  They run on their own once the folder is added.

## 1. Isolate the lab and check the toolchain (both)

```
sudo nft -f testbed/lab-firewall.nft
ping -c1 192.168.56.10 ; ping -c1 1.1.1.1          # the first answers, the second must fail
openssl list -kem-algorithms | grep X25519MLKEM768
.venv/bin/python -m pytest -q tests/test_testbed.py
```

- [ ] The lab address answers, the internet does not.
- [ ] Hybrid key exchange is listed, and the testbed tests pass.

## 2. Start the agents and run a short replay

**gw**, terminal 1:
```
taskset -c 0 .venv/bin/python testbed/gateway_agent.py --listen 192.168.56.10
```
**attacker:**
```
.venv/bin/python testbed/client_agent.py --gateway 192.168.56.10 --hours 6
```

- [ ] The client shows a progress line in simulated hours and ends with `"same_rotation_times": true`.

## 3. Measure the real cost of one rotation (no netem, nothing else running)

**attacker:**
```
taskset -c 0 .venv/bin/python testbed/measure.py --gateway 192.168.56.10 --repetitions 2000 --output results/testbed/cpu
```

- [ ] `results/testbed/cpu/summary.json` has medians for both regimes. The progress line counts rotations.

## 4. Replay every policy with the emulated link

**both:** `sudo bash testbed/netem.sh set <interface> 10ms 1ms 0.1%` (`enp0s8` on gw, `eth1` on attacker).

**attacker:** RQ1 policies, both regimes for RQ2, and the hardened ones for RQ3.
```
mkdir -p results/testbed/scenarios
for p in static bbkr tre calis rocket hardened hardened_rocket; do for r in classical hybrid; do
  .venv/bin/python testbed/client_agent.py --gateway 192.168.56.10 --policy $p --regime $r \
    --influence 1 --lag 300 --hours 48 --output results/testbed/scenarios/${p}_${r}.json > /dev/null
done; done
.venv/bin/python testbed/measure.py --gateway 192.168.56.10 --repetitions 2000 --output results/testbed/latency
.venv/bin/python -c "
import json,glob
for f in sorted(glob.glob('results/testbed/scenarios/*.json')):
    d=json.load(open(f)); print(f.split('/')[-1], d['same_rotation_times'], d['rotations_testbed'])"
```

- [ ] All 14 lines say `True`.
- [ ] Median testbed latency is close to the simulated one (about 1.5 round trips).

Then stop the gateway with Ctrl+C and, on both VMs, run `sudo bash testbed/netem.sh reset <interface>`.

## 5. Smoke test the grid (gw)

```
make results-tiny
```

- [ ] Four stages finish, one progress line each. Takes about a minute.

## 6. Delete the old results (both)

```
cp -r results /tmp/results_ref
rm -rf results/main.csv results/controls.csv results/sensitivity.csv results/induce.csv \
       results/tables results/figures results/rq3 results/rq3_rocket
```

## 7. The long runs

Pick one. Your docs measured about 40 minutes for the grid and about 85 for both RQ3 studies on four cores.
On two vCPUs expect roughly twice that.

**Fast: both VMs at once.**

**gw:**
```
nohup .venv/bin/python scripts/run_all.py > run_all.log 2>&1 &
tail -f run_all.log
```
**attacker:** both RQ3 studies, tune and then test for BBKR and then for ROCKET:
```
nohup make rq3 > rq3.log 2>&1 &
tail -f rq3.log
```
- [ ] `run_all.log` ends with `main`, `controls`, `sensitivity` and `induce`.
- [ ] `rq3.log` shows `chosen ...` for both studies and ends without an error. The test stage refuses to start if
  the tuning gave different knobs than the committed `configs/rq3_chosen.json` or `rq3_rocket_chosen.json`
  (`git status` shows them as changed). That would mean the tuning did not reproduce. Write down the difference,
  run `git checkout configs/rq3_chosen.json configs/rq3_rocket_chosen.json`, then continue with
  `.venv/bin/python scripts/run_rq3.py --stage test` and, for the second study, add `--base rocket`.

**Simple: one VM.**
```
nohup sh -c "make rq3 && make results" > long.log 2>&1 &
tail -f long.log
```
`make rq3` goes first so the analysis in `make results` can see the RQ3 results.

## 8. Tables and figures (gw)

After the fast route, copy the RQ3 results over, from the **attacker**:
```
scp -r results/rq3 results/rq3_rocket lab@192.168.56.10:netsec/results/
```
Then on **gw** (this is the analysis part of `make results`, without rerunning the grid):
```
PYTHONPATH=src .venv/bin/python -m rotation.analysis
```

- [ ] Six numbered status lines, then `results/tables/answers.json` and the five figures exist.

## 9. Cross-check (gw)

```
git status --short results/
git diff --stat -- results/
make check
```

- [ ] No CSV or table differs. A difference in the last digit is possible with other library builds. A different
  verdict in `answers.json` is not.
- [ ] Figures: open each PNG next to the one in `/tmp/results_ref/figures`.
- [ ] `make check` lists each step as it finishes, then ends with `GATE PASSED`.
- [ ] When `docs/final` is back: `.venv/bin/python scripts/build_docs.py --check` reports no difference.

## 10. Feed the VM measurements back (gw, last)

```
.venv/bin/python testbed/apply_measurements.py results/testbed/cpu/summary.json
.venv/bin/python testbed/apply_measurements.py results/testbed/cpu/summary.json --write
.venv/bin/python scripts/run_all.py --stage sensitivity
PYTHONPATH=src .venv/bin/python -m rotation.analysis
```

- [ ] Only the `measured_costs` rows of `sensitivity` change. Do this after the cross-check, or the differences
  from step 9 get mixed up with it.

## 11. Clean up (both)

```
sudo nft delete table inet rotation_lab
git status --short
git add results && git commit -m "Regenerated results on the VMs"
```

Delete `/tmp/results_ref` when you are satisfied. `git diff main..vm-run -- results` shows what changed later.
