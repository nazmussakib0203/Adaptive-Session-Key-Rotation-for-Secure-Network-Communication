# Analysis plan for RQ1 and RQ2

Written and committed before any run on TEST seeds.

**Data.** Main grid: 5 policies, 17 attacker cells (influence 0 to 1, lag 0 to 30 min), 2 regimes, 20 TEST seeds.
A cell is one (influence, lag) pair. Cells with influence above 0 count as closed-loop.

**RQ1.** Metric: mean exposure per compromise, averaged over the 16 closed-loop cells, classical regime. The policy
with the lowest mean is the answer if its paired difference from the runner-up has a 95 % bootstrap interval
(10,000 resamples over seeds) that excludes zero. Rotations per day are always shown beside it. Each adaptive policy is
also compared with a plain timer that rotates equally often in the same cell. Exposure per rotation is
reported once, as a secondary figure, because the proposal words RQ1 that way.

**RQ2.** Three orderings of the five policies are compared between regimes within each cell:
1. mean exposure;
2. CPU time spent (client plus gateway);
3. efficiency: CPU seconds per hour of exposure removed relative to static. Static has no value here, so this uses four.

The proposal's expectation concerns cost per unit of exposure reduction, so ordering 3 decides the verdict.
Spearman's rho per cell is averaged over cells, with a 95 % bootstrap interval over seeds and cells.
Kendall's tau and the share of flipped pairs are also given.
- Reversal: mean rho below 0.5 **and** the whole interval below 0.5.
- Negative result: mean rho of 0.5 or more. Anything else is inconclusive.

**Reference.** Rho between two halves of the classical seeds shows how stable the ordering is within one regime.

**Expected in advance.** Hybrid cost is a fixed multiple of classical cost and rotations take milliseconds, so rho near
1 is expected unless the gateway is close to overload. The load sweep tests that case.

**Sensitivity runs** use TUNE seeds, influence 0, 0.5 and 1, lag 0: gateway sessions, measured key-exchange costs,
ROCKET record rate, how much of BBKR's structural channel can be hidden, and TRE's quiet period.
