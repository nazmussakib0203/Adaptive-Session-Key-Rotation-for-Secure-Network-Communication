# Plan for RQ3 (exploratory): can the best adaptive policy be hardened?

Written and committed before any RQ3 run on TEST seeds. Machine-readable part: `configs/grid_rq3.yaml`.

**Base policy: BBKR.** "Best-performing" has two readings after RQ1. ROCKET has the lowest mean exposure (18.8 min) but rotates
33 times a day and beats an equally frequent timer by about 5 min. BBKR has 22.9 min at 2.4 rotations a day, about 308 min
better than an equally frequent timer. BBKR was chosen because its signal, not its rotation rate, does the work, and because
ROCKET's rate rests on one assumption. This choice was made **after** seeing the main grid, and is therefore tested on other
seeds. The original file is never edited; the variant is a subclass.

**Knobs (five).** Age cap, cooldown, threshold jitter, limited trust recovery (the poisoning guard), and extra
evidence in the hybrid regime. Sources are in `docs/RESEARCH_LOG.md`.

**Tuning.** 32 random knob combinations on 8 TUNE seeds, 4 attacker cells (influence 0.5 and 1, lag 0 and 15 min) and
both regimes. The winner has the lowest mean exposure among combinations that do not rotate more, and do not raise more
false alarms, than the original in either regime. If none qualifies, the lowest-exposure one is carried forward and
the constraint failure is reported.

**Test.** 30 TEST seeds that the main grid did not use, because the main grid chose the base policy. Attackers:
1. the original closed-loop adversary;
2. `blend`, an attack that was not used while tuning the knobs;
3. a re-optimised adversary: for each policy, the single tactic and starting stealth that hurt it most on TUNE seeds.

Also tested: no attacker influence, induced rotations, an ablation that switches off one knob at a time, and a timer
that rotates as often as the hardened policy.

**Supplement, added after the sensitivity runs and before any RQ3 run.** Those runs showed that BBKR fails when its structural channel can be hidden
completely. Both policies are therefore also run under that assumption (`fully_hideable`). It does not affect the verdict.

**Success.** All of these must hold against attacker 1, in **both** regimes, with 95 % paired bootstrap intervals over
seeds (10,000 resamples):
- mean exposure is lower than the original's, and the interval of the difference excludes zero;
- mean CPU cost per day is not higher (together with the first point, this is a Pareto improvement);
- mean false rotations per day are not higher;
- mean exposure is lower than that of the equally frequent timer, and the interval excludes zero.

Anything else is reported as "criterion not met". Attackers 2 and 3 show whether a gain generalises; they do not
change the verdict.

**Expected in advance.** About 19 of BBKR's 22 minutes of exposure pass before the attacker does anything visible.
No detector-side safeguard can shorten that part without rotating more often, so any gain is limited to a few minutes.
