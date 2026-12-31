# Plan for the second part of RQ3 (exploratory): can ROCKET be hardened?

Written and committed before any tuning or TEST run of hardened ROCKET. Machine-readable part: `configs/grid_rq3_rocket.yaml`.

**Why.** The first part hardened BBKR (`docs/RQ3_PLAN.md`). The project owner then chose ROCKET, the policy with the lowest mean
exposure in RQ1. This plan was written **after** the results of RQ1 and of the BBKR part were known. Both parts are reported,
whatever the outcome here.

**Knobs (five).** Age cap, cooldown, a random budget (never above ROCKET's 0.95), a limit on how calm conditions are believed to be
(the poisoning guard: the attacker stretches key lifetimes by steering conditions), and a surge alarm on the record rate.
BBKR's trust recovery and extra-evidence knobs have no counterpart, because ROCKET keeps no trust.

**Tuning, attackers and tests** are the same as for BBKR: 32 random combinations on 8 TUNE seeds, 4 attacker cells, both
regimes, the same selection rule, then 30 TEST seeds. The TEST seeds are numbers 51 to 80, which nothing has used so far.

**Success** uses the same four conditions as for BBKR, against the original attacker, in **both** regimes, with 95 % paired
bootstrap intervals over seeds (10,000 resamples):
- mean exposure is lower than ROCKET's, and the interval of the difference excludes zero;
- mean CPU cost per day is not higher;
- mean false rotations per day are not higher;
- mean exposure is lower than that of the equally frequent timer, and the interval excludes zero.

**Two reservations fixed in advance.** They do not change the verdict, but any success must be reported together with them.
1. *Leakage.* A cooldown can let a key outlive ROCKET's budget. The highest leakage of any key is recorded. If it reaches 1,
   ROCKET's own model says that the whole key was recoverable, and a success was bought by giving up what ROCKET is for.
2. *Surge alarm.* The simulator's benign record rate is constant, so a surge is easy to see. Real traffic is bursty. The
   supplementary test `bursty_traffic` lets the benign rate vary (log-normal, standard deviation 0.5, memory of about 8 min).

**Expected in advance.** ROCKET rotates almost like a timer, but the attacker can stretch its intervals. For the same number of
rotations, equal intervals give less exposure than unequal ones, so limiting the stretch and adding a cooldown may meet the
criterion. The gain should be a few minutes, and the cooldown will probably break the leakage budget.

**Supplement, added after tuning and before any TEST run.** The selected combination had a **longer** exposure than ROCKET on TUNE
seeds (26.7 against 21.9 min): every combination that rotated no more than ROCKET did, and all of them let keys outlive the
leakage budget. The verdict on TEST seeds is therefore expected to be negative. One more setting is tested because it looked
useful on TUNE seeds although it breaks the cost condition: surge alarm, random budget and a 90-minute age cap, no cooldown. It was the
lowest exposure among the settings that kept the leakage budget and added fewer than five rotations a day (17.4 min, 3.7 more
rotations a day). It is compared with ROCKET, with a timer of the same rate, and under bursty traffic. It cannot change the verdict.
