# Adaptive session key rotation benchmark

When should a long-lived session key be replaced? A fixed timer is simple but slow to react. Detectors can
trigger a rotation when something looks wrong, but an attacker who knows this can try to stay quiet, or can
trigger fake alarms to burn the defender's CPU. This project compares five answers to that question in a
simulation, and checks the cost side against a real key exchange on two virtual machines.

The work answers the research proposal *Adaptive Session Key Rotation for Secure Network Communication: A
Comparative Evaluation of Rotation Signals Under Closed-Loop Adversary and Hybrid Post-Quantum Key Exchange*.
All research results (RQ1 to RQ3) come from the simulator. The VM testbed only measures what one rotation
costs and checks that the real gateway takes the same decisions as the simulator.

## What is compared

| Policy | When it rotates the key |
|---|---|
| Static 24 h | Every 24 hours. This is the control. |
| BBKR | A trust score built from three channels (behaviour, context, graph) falls below 0.35. |
| TRE | A blended threat score (XGBoost and Isolation Forest) crosses a threshold that adapts daily. |
| CALIS | On a schedule: the interval (10 to 100 min) shrinks when payload entropy and size are high. |
| ROCKET | A leakage budget is used up. Each encryption adds 1/NT, and the key is replaced at 0.95. |

Every rotation is a fresh key exchange, either classical **X25519** or hybrid **X25519MLKEM768** (X25519 plus
ML-KEM-768). The attacker is closed-loop: it only learns from the rotations it can see, shapes the telemetry
the detectors read (pulses, mimicry, slow baseline drift, threshold poisoning, flattened content, steered
conditions) and pays a speed penalty for hiding. A separate attack tries to provoke useless rotations.

The key measure is the **exposure window**: the time from the moment an attacker holds the session state
until the next successful rotation.

## Research questions

- **RQ1.** Which signal gives the shortest exposure window against the closed-loop attacker, compared with the
  static timer?
- **RQ2.** Does the ranking of policies change when the key exchange goes from classical to hybrid? We compare
  the Pareto frontiers and the Spearman rank correlation with bootstrap intervals. The rule from the proposal:
  rho below 0.5 with non-overlapping intervals means the ranking flipped; otherwise it carries over.
- **RQ3 (exploratory, not in the submitted proposal).** Can a small change to the best policy shorten its
  exposure or lower its cost in both regimes without more false alarms? We tried five safeguards on BBKR and
  five on ROCKET.

## What came out

These are the headline results of the committed run (`results/tables`, `results/figures`).

- **RQ1.** ROCKET has the shortest mean exposure (about 19 min), then BBKR (23), CALIS (25), TRE (36) and the
  static timer (919). ROCKET leads BBKR by about 4 minutes but rotates more than ten times as often, so BBKR
  gets the most out of each rotation.
- **RQ2.** The ranking does not change (rho = 1.0). Hybrid makes every rotation more expensive by about the same
  factor, so this is a negative result.
- **RQ3.** Neither hardened version met the criterion we set before looking at the test seeds.

## How the simulation works

A session runs for a simulated period. The telemetry model produces benign traffic and the signals each policy
reads. At a random time the session is compromised and the attacker starts to act. The policy decides each epoch
whether to rotate, and a rotation takes as long as the link, the gateway queue and the CPU cost of the key
exchange allow. All policies see the same traffic and the same compromise for a given seed, so differences
between them are not luck of the draw. Seeds are split into a tuning set and a test set, and the test set is
only used for the reported results.

BBKR and TRE normally use trained models (GRU, XGBoost and so on). Here they read artificial scores that match
the accuracy published in their papers (surrogate detectors). Every parameter lives in
`configs/calibration.yaml` with its source, and values we could not find are marked `ASSUMPTION`.

## Folders

```
src/rotation/     the simulator: sim_core, telemetry, adversary, crypto_cost, metrics, runner,
                  analysis, progress, and policies/ (one file per policy, plus the hardened ones)
configs/          calibration.yaml, the experiment grids, seeds, and the chosen RQ3 settings
scripts/          run_all.py, run_rq3.py, run_phase.py and a few helpers
validation/       one script per policy, checking it against the number its paper reports
tests/            unit, invariant, metamorphic and determinism tests (golden files in tests/golden)
app/demo.py       the web console (Streamlit) for stepping through a single run
testbed/          gateway and client agents, real key exchange, rotation-cost measurement
results/          CSV files, tables and figures from the committed run
docs/             the plans and the VM guide (see below)
RUN_SHEET.md      step-by-step commands for the two VMs
```

## Running it

Needs Linux or macOS, Python 3.11 and make.

```
make setup          # virtual environment with the pinned packages
make results-tiny   # small version of every stage, about a minute
make check          # lint, types, tests, validation against the papers
```

| Command | What it does |
|---|---|
| `make results` | Full grid, then the tables and figures. About 40 minutes on four cores. |
| `make rq3` | Tunes and tests both hardened policies. About 85 minutes on four cores. |
| `make console` | Web console on http://127.0.0.1:8501 |
| `make check-upto N=3` | The quality gate for the phases up to 3 |

Long commands print a progress line to stderr: a counter, percent, speed and time left that redraws in place
on a terminal. If you redirect the output to a file (`nohup make results > run.log 2>&1 &`) it writes one plain
line every 30 seconds instead. The results do not depend on the number of workers.

Run `make rq3` before `make results` if you want the RQ3 tables and figures in the same pass. The analysis step
reads whatever RQ3 results exist.

## Two virtual machines

`docs/DEPLOY_VM.md` describes the lab: an Ubuntu gateway and a Kali machine for the client and attacker, on an
isolated host-only network. The agents refuse any address outside `192.168.56.0/24`. `RUN_SHEET.md` has the
commands in order, marked by machine.

## Limits

- The detectors are surrogates, not trained models, and several parameters are assumptions. The sensitivity
  runs show which results depend on them: BBKR's lead needs a part of its structural channel to be impossible
  to hide, and ROCKET's exposure depends on how many network records count as one encryption.
- The testbed has been run on one machine over loopback, never on two VMs. Steps for `netem`, the firewall and
  the network setup are untested.
- There is no licence file yet. Choose one before the repository is made public.

## Sources

1. Anand, Ponce, Duong. BBKR. ACM Workshop on Secure and Trustworthy CPS, 2026. doi:10.1145/3806008.3811702
2. Gilliard, Liu. CALIS. J. King Saud Univ. Computer and Information Sciences 38(6), 2026. doi:10.1007/s44443-025-00404-9
3. Reefat et al. ROCKET. IEEE VTS 2026. doi:10.1109/vts69484.2026.11563323
4. Elhajj. TRE. SECRYPT 2026. doi:10.5220/0015081800004103
5. Gomez-Cambronero et al. Layered TLS 1.3 handshake analysis. arXiv 2603.11006
6. IETF draft-ietf-tls-extended-key-update; RFC 8645 (re-keying); Abdalla and Bellare, ASIACRYPT 2000
