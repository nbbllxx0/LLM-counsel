# Structural report review benchmark

## Amended Tier 1 development

The live harness uses Codex CLI 0.170.0 and low reasoning effort. The producer, single verifier and replay-assisted verifier use `gpt-6.1-sol`. The council reuses the single-verifier vote and adds independent `gpt-6-astra` and `gpt-6.1-terra` votes. The CLI catalog reported all three exact identifiers. Three fresh hosted configuration checks returned valid ABSTAINs before the pilot. The per-turn JSON did not expose an independent model identifier. The verification record retains both the catalog identifier and the per-turn field. A zero-inference loopback probe observed empty regular and embedded tool lists for each identifier. [Verification records](runs/dev/model_verification.jsonl) · [Development ledger](runs/dev/ledger.jsonl)

| Development evidence | Observed |
| --- | --- |
| Live pilot call coverage | 4/4 producers and 32/32 reviewers, following the 3 identifier checks |
| Reports and engineering checks | 8/8 routine-eligible reports on 4 fixtures, 4 independent clean anchors, 4 consequential faults and 96 required claims |
| Solver work | 12 production combination solves, 12 independent reference combination solves and 8 partial replays. The public and analytical anchor validation used 6 separate solves |
| Replay results | 2 discrepancies and 6 matches, with both checked consequential discrepancies forwarded |
| Producer normalization | 4/4 JSON proposals, 10 repaired entries and 0/4 fallbacks |
| Workstation timing | 7.112 elapsed minutes and 0.524 measured local CPU minutes through development scoring |

| Policy or solo member | Catches / faults | Faulty releases | Clean HOLDs | Triage / reports | Forwarded IDs | Wall seconds per report | CPU seconds per report |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| S | 4/4 | 0/4 | 0/4 | 4/8 | 4 | 12.74 | 0.365 |
| Astra | 4/4 | 0/4 | 0/4 | 4/8 | 4 | — | — |
| Terra | 3/4 | 0/4 | 0/4 | 4/8 | 4 | — | — |
| C | 4/4 | 0/4 | 0/4 | 4/8 | 5 | 30.13 | 1.102 |
| R | 4/4 | 0/4 | 0/4 | 4/8 | 4 | 8.87 | 0.332 |

No pilot verdict was invalid or unavailable. S and Astra tied for the highest observed solo catch count. The added-member metrics use the council's existing votes. Pilot outcomes validate instrumentation and describe only these four development fixtures. The measured setup and schema-maintenance drill, paired intervals, and call and token accounting are retained with the pilot outputs. [Numeric subset](results/subset.json) · [Pilot summary](runs/dev/summary.json) · [Pilot costs](results/pilot_costs.json) · [Setup and maintenance](runs/dev/setup.json)

## Tier 1 zero-call prerequisite and request

An initial dry-run attempt stopped after 134 scheduled combination solves because the harness applied the seed-stage local CPU cap as a binding run total. That stage cap was zero at the CPU clock resolution. The attempt consumed 0.034387 instrumented wall seconds, 0.015625 CPU seconds and zero model calls. The full dry-run plan with one candidate allowed 61.684886 wall seconds and 69.878906 CPU seconds. The harness now enforces that run total, charges the measured stopped attempt against it and logs local stage deviations. The attempt stopped before the reference gate, stub verdicts or replays. The retry began at the same prescribed seed and kept the engineering and statistical methods. [Stopped attempt](runs/dry-scope-cap-stop/blocked.json) · [Retry budget](runs/dry/budget.json)

The first eligible candidate followed a rejection at seed 73037, where the portal-frame uncovered cell split 5 false passes and 7 false failures. Seed 73038 met the 6/6 gate in each family-by-coverage cell. The completed dry run exercised 288 combination solves, 96 partial replays, 24 stub producers and 432 stub reviewer slots. It separately sealed and scored the 72-report mandatory block, the 12-trial repeat block and the 24-report unedited block. The completed dry run used 16.900 instrumented wall seconds and 11.047 measured local CPU seconds. With the stopped attempt charged, the work remained within 62.088 wall seconds and 69.879 CPU seconds. Local deviations are recorded with their observed values and caps. [Seed decisions](runs/dry/seed_search.jsonl) · [Dry ledger](runs/dry/ledger.jsonl) · [Local deviations](runs/dry/budget_deviations.jsonl) · [Freeze](runs/dev/freeze.json)

| Fresh held-out plan | Calls | Solves | Wall minutes cap | Local CPU minutes cap |
| --- | ---: | ---: | ---: | ---: |
| Mandatory | 312 | 216 | 134.084 | 4.219 |
| Mandatory and repeats | 360 | 216 | 153.958 | 4.867 |
| Mandatory and eligible unedited reports | up to 408 | up to 240 | 173.876 | 5.519 |
| Mandatory and both optional blocks | up to 456 | up to 240 | 193.749 | 6.167 |

The configured full command verified the dry-run freeze and stopped at the fresh-approval prerequisite. No amended Tier 1 held-out producer or reviewer call was attempted. The request gives exact plan totals and per-call caps. The status export records zero live first trials. Stubs do not contribute to policy estimates. [Call request](llm_call_request.json) · [Author decision](author_request.json) · [Held-out status](results/full.json)

## Tier 2 calibration 2

The initial launch stopped during a cross-folder path check with zero calls and solves. The corrected command verified the Tier 1 dry corpus against its freeze using the baseline workspace as the path root. Calibration excluded seed 83017 because calibration 1 used it. Seed 83018 passed on the first build with 36 production and 36 independent reference combination solves. Its 12 new fixtures supplied 12 unreviewed clean anchors and 24 routine-eligible faulty reports. Each mechanism filled its eight parity cells with two reports in each even cell and one in each odd cell. Each mechanism contributed six covered faults, six uncovered faults, six false passes and six false failures. The calibration reports contained 432 required claims. Both mechanisms had reference margins from 0.04105 to 0.04332. [Calibration build and cells](tier2/calibration2/runs/dev/gate.json) · [Seed and budget records](tier2/calibration2/runs/dev/seed_search.jsonl)

| Cue check | Pairs or paths | Minimum vector residual or matching targets |
| --- | ---: | ---: |
| Authoritative applied loads | 36 pairs | 0.0308124 |
| Authoritative assembled free loads | 36 pairs | 0.0111408 |
| Authoritative displacements | 36 pairs | 0.511272 |
| Submitted applied loads | 108 pairs | 0.0308124 |
| Submitted assembled free loads | 108 pairs | 0.0111408 |
| Visible scalar targets | 337,464 paths | 0 matches |
| Correct fault targets | 10,944 paths | 0 matches |

| Mechanism | Verified catches | Valid dispositions | One-sided exact 95% upper limit | Decision |
| --- | ---: | --- | ---: | --- |
| Propagated load-factor error | 12/12 | 12 HOLD | 100% | Ineligible |
| Near-threshold extraction error | 7/12 | 7 HOLD, 4 RELEASE, 1 ABSTAIN | 81.90% | Retained |

All 24 scheduled S calls returned valid responses in distinct fresh sessions. There were no producer, added-reviewer or replay-assisted calls before the selection seal. The measured calibration and seed build used 7.869 instrumented wall minutes and 0.392 local CPU minutes. The exact selection rule admitted only near-threshold extraction. These estimates describe development selection. [Sealed selection and 24 dispositions](tier2/calibration2/runs/dev/selection.json) · [Executed calibration ledger](tier2/calibration2/runs/dev/ledger.jsonl) · [Independent verification and cue evidence](tier2/calibration2/results/calibration_verification.json) · [Numeric subset](tier2/calibration2/results/subset.json)

### Post-selection timing

The four authorized timing calls and two development replays completed after selection. They reused the calibration corpus solves and the first calibration S call supplied the S role timing. This stage used 110.166 instrumented wall seconds and 17.234 measured local CPU seconds, including validation of the shared policy setup. The initial local workload profile exceeded the summary size limit after the timing slots completed. Its temporary ledger was not persisted, so its precise wall and CPU costs are unavailable. The compact-format recovery reused the four saved responses and two measured replay timings. Its projected packets used receipt-schema placeholders from sealed development records and used zero additional hosted calls or numerical solves. The successful profile used 31.349 instrumented wall seconds and 30.938 local CPU seconds. [Timing ledger](tier2/calibration2/runs/dev/timing/ledger.jsonl) · [Recovery record](tier2/calibration2/runs/dev/timing/profiling_recovery.json) · [Profile ledger](tier2/calibration2/runs/dev/timing/profile_ledger.jsonl)

### Tier 2 zero-call prerequisite and request

The dry run accepted seed 83037 after verifying fixture disjointness, clean references, fault allocation and both cue gates. The 96 fixtures supplied 288 stub-reviewed reports, including 96 clean anchors and 192 near-threshold extraction faults. Each of the eight family-by-coverage-by-direction cells had 24 faults. Reference margins ranged from 0.04104 to 0.04335. The dry run used 288 production solves, 288 reference solves, 288 partial replays, 96 producer stubs, and 1,152 review stubs. The sealed dry-run path used 50.554 instrumented wall seconds and 33.203 CPU seconds against binding totals of 77.906 and 97.688 seconds, respectively. [Dry-run budget](tier2/calibration2/runs/dry/budget.json) · [Dry-run seed gate](tier2/calibration2/runs/dry/seed_search.jsonl) · [Freeze](tier2/calibration2/runs/dev/freeze.json)

The Tier 2 request binds one batch of 1,248 calls and 864 solves to caps of 1,013.718 wall minutes and 157.704 local CPU minutes. The configured full command stopped at the fresh-approval prerequisite. The two tiers together used 67 fresh development calls, comprising 3 identifier checks, 36 Tier 1 pilot calls, 24 Tier 2 calibration calls and 4 Tier 2 timing calls. Both new held-out populations have zero live first trials. The held-out policy comparisons and efficiency estimates remain unmeasured. [Tier 2 call request](tier2/calibration2/llm_call_request.json) · [Tier 2 held-out status](tier2/calibration2/results/full.json)

## Commands and implementation

- Ran `python .probe_cli.py` with a loopback destination. The first check timed out at its short startup allowance. The 90-second local allowance yielded all three tool-free captures.
- Ran `python bench.py dev --fixture-seed 1729 --order-seed 1733 --out runs/dev` and scored the saved pilot.
- Ran `python bench.py dry-run --fixture-seed 73037 --order-seed 73039 --bootstrap-seed 73063 --repeat-seed 73079 --dev runs/dev --out runs/dry`, including the documented recovery from the incorrectly scoped CPU stop.
- Ran the full command in [experiment.json](experiment.json) to the fresh-approval boundary.
- Ran `python bench.py hard-dev --fixture-seed 83017 --order-seed 83019 --out runs/dev` from the kept Tier 2 calibration 2 folder and checked the sealed calibration from saved records using `python verify_calibration.py`.
- Ran the full command in the [Tier 2 experiment](tier2/calibration2/experiment.json), which completed the frozen zero-call dry run and reached the fresh-approval boundary.
- Adapted the existing harness to the exact GPT-only roles and kept the fixture, response, reference and replay implementations. Added the requested solo comparisons from saved votes and the directional zero-event interpretation. Froze the 25 exact rational case mixes and wrote detailed workload and authoring scenarios to a compact summary companion.

## Preserved records

An earlier collection using GPT-6.2 Astra, GPT-6.2 Sol and Claude Opus 5.5 was run and seen before withdrawal after an operator error in pinning the subject versions. The withdrawn reports, scores, calibrations, approvals, freezes and launch ledgers are preserved. The Tier 2 cue rules were designed after withdrawn calibration 1. Amended-study budgets and results use fresh measurements. Calibration 1 fixture identities are retained for disjointness checking. [Withdrawn archive](runs/withdrawn-6.2-subjects) · [Preserved cue preflight](tier2/calibration2/cue_preflight_status.json)

Human effort was unmeasured. The designed report mixture supplies no estimate of natural residual-error prevalence.

## Authorization review before amended launches

The supervisor's first 456-call note cited the digest of the archived freeze at `runs/withdrawn-6.2-subjects/runs/dev-budget-final/prior-active-freeze.json`, which specified GPT-6.2 Astra, GPT-6.2 Sol and Claude Opus 5.5. The amended Tier 1 and Tier 2 requests matched their separate active freezes and waited for matching approvals. The Tier 1 request was restored byte for byte from the saved request after the supervisor response. The subsequent decision authorized both amended launches. [Tier 2 request](tier2/calibration2/llm_call_request.json) · [Author decision](author_request.2.approve.json)

Previous invocations of the configured full commands verified the saved zero-call prerequisites and exited at the approval check. Read-only checks verified the Tier 1 development manifest, three low-effort identifier checks, calibration 2 selection, and both sealed requests. The authorization review used zero hosted calls and zero solver jobs. The two held-out result files retain their pending status with 0 of 72 and 0 of 288 live first trials. [Tier 1 status](results/full.json) · [Tier 2 status](tier2/calibration2/results/full.json)


## Approved amended held-out launches

The authors selected Tier 1 mandatory, repeats and eligible unedited reports under the amended with-both plan, and the separate Tier 2 mandatory plan. Both saved dry runs, source hashes, freeze records, plan hashes and per-call caps verified before launch. The approvals record the authorized totals of 11,624.967006827299 wall seconds and 370.01953125 local CPU seconds for up to 456 Tier 1 calls, and 60,823.06354244594 wall seconds and 9,462.2578125 local CPU seconds for 1,248 Tier 2 calls. The existing subset exports were retained after verifying the corresponding development records. [Tier 1 approval](approvals/full.json) ? [Tier 2 approval](tier2/calibration2/approvals/full.json)

### Tier 1 cap stop

Ran the full command from `experiment.json`. It reused the sealed zero-call prerequisite and completed 72 production and 72 independent reference combination solves. The first held-out producer was the sole attempted call. It timed out with a fresh session after 36.555759 wall seconds against a 36.755667-second wall cap. Its measured local CPU time was 16.09375 seconds against a binding per-call cap of 0.796875 seconds, an excess of 15.296875 seconds. The launch ledger records 36.627692 wall seconds and 16.203125 local CPU seconds. The runner stopped before assembling the corpus or dispatching any reviewer. There are zero completed primary trials out of 72, zero repeat trials out of 12, and zero unedited trials, with proposal eligibility undetermined. There was no replay, seal or scoring join. The status export records the blocked comparison. [Stop record](runs/full-cap-stop/blocked.json) ? [Stopped ledger](runs/full-cap-stop/ledger.jsonl) ? [Tier 1 status](results/full.json)

The first Tier 1 identifier verification used 15.1875 local CPU seconds, while the immediately following scheduled producer timing used 0.4375. The held-out launch was a fresh process. The comparable Tier 2 development producer used 15.875 local CPU seconds on its first call. This supports a startup-cost diagnosis. The approved plans and per-call caps remain intact.


### Tier 2 cap stop

Ran the full command from `tier2/calibration2/experiment.json` in its own working folder. The regenerated corpus matched the selected dry-run corpus and passed the live engineering gate. All 96 producer calls completed, with 192 repaired entries and zero fallbacks. The run completed 288 production and 288 independent reference combination solves, plus 25 partial replays. It collected 24 of 288 first trials, with 11 portal-frame and 13 continuous-beam reports. The next trial stopped during its Astra slot, which used 0.609375 local CPU seconds against a binding per-call cap of 0.5859375 seconds, an excess of 0.0234375 seconds. The call returned in 45.217834 wall seconds, inside its wall cap. [Stop record](tier2/calibration2/runs/full-cap-stop/blocked.json) ? [Stopped ledger](tier2/calibration2/runs/full-cap-stop/ledger.jsonl)

The Tier 2 launch attempted 193 calls out of 1,248, comprising 96 producer calls and 97 reviewer calls. The reviewer split was 24 S, 25 Astra, 24 Terra, and 24 R. Sixteen Terra calls timed out, and token counts were returned for 180 of 193 attempted calls. The ledger records 4,156.167685 wall seconds and 90.125 local CPU seconds. The stop occurred within the approved overall limits and before the mandatory block could seal. [Tier 2 status](tier2/calibration2/results/full.json)

### Status of the comparison

The two stopped held-out launches account for 194 attempted calls and 745 completed combination or replay solves. The 67 fresh development calls remain separately accounted for, including the three identifier verifications. No held-out collection sealed, so there are no confirmatory catches, false-release or false-HOLD estimates, coverage interactions, or effort-per-catch estimates. The 24 unsealed Tier 2 trial records are preserved and the scorer has not joined them to private labels. Calibration 2 still supports retaining near-threshold extraction for a future approved collection. Neither stopped run is a new calibration. [Tier 1 status](results/full.json) ? [Tier 2 status](tier2/calibration2/results/full.json) ? [Archived decision request](runs/answered-cap-recovery-request.json)

The decision request proposes five development timing calls per chosen tier, with zero new solves or replays, before submitting any replacement plan. Both existing approvals, freezes, caps and stopped live directories were preserved.

## Operator-approved recovery

The supervisor authorized the cap amendment and continuation. It floors each model attempt at 300 wall seconds and 120 child CPU seconds. A cutoff can be retried once within the approval. An unavailable response becomes an ABSTAIN. The original measured aggregate wall and CPU limits still bind. Tier 1 has a 456-attempt ceiling. Tier 2 has 1,248 scheduled slots and separately accounts for the 16 authorized Terra redispatches. The original plans and freezes remain available. The cap amendment changes the hosted execution rules while using the frozen prompts, subjects, engineering gates, comparator decisions, and scorer. [Tier 1 amendment](runs/dev/operator-freeze.json) · [Tier 2 amendment](tier2/calibration2/runs/dev/operator-freeze.json)

Ran `python -u operator_preflight.py`, `python -u operator_collection.py prepare --tier 1`, `python -u operator_collection.py prepare --tier 2`, `python -u operator_collection.py full --tier 1`, and `python -u operator_collection.py full --tier 2`. The repeated Tier 1 zero-call prerequisite found the same first eligible corpus, passed all three stub blocks, and performed isolated scoring. It used 288 combination solves, 96 partial replays, and 456 stub slots with zero hosted calls. It measured 16.762 instrumented wall seconds and 11.078 local CPU seconds against the binding dry-run totals of 62.088 and 69.879 seconds. [Dry-run budget and checks](runs/dry-operator/budget.json)

Tier 1 retained its stopped launch separately and began a fresh live collection. Tier 2 retained 96 producer responses and 24 recorded first trials, and uses the original seeded schedule for the remaining slots. Its interrupted Astra attempt has a recorded session, latency, CPU time and tokens. The harness lost the response before persistence, so that slot is recorded as unavailable. The interrupted trial's successful live replay also had no persisted receipt. The recovery uses the sealed receipt from the identical dry input, after checking exact live-to-dry packet agreement and matching the saved successful live receipts. No additional replay solve is charged for that report. [Tier 1 original stop](runs/full-cap-stop/blocked.json) · [Tier 2 original stop](tier2/calibration2/runs/full-cap-stop/blocked.json)


## Tier 1 interpretation

All three policies and both added reviewers caught 48/48 consequential faults. All primary catch contrasts had zero discordant catches and paired intervals of [0, 0]. The one-sided fixture-level bound was 7.82 additional catches per 100 screened reports in each direction, so a gain of five remains compatible with the designed mixture. The council and replay-assisted verifier both eliminated the single verifier's 4 clean HOLDs. The council had no shared false accusations. Replay assistance forwarded 24 of 24 covered discrepancies to triage.

Sequential review averaged 11.845 seconds for S, 28.778 seconds for C and 7.834 seconds for R. Their respective mean local CPU seconds were 0.352, 1.031 and 0.342. Both incremental catch yields were zero in all 25 frozen weighting scenarios. The effort-per-added-catch ratios, crossovers and replay authoring thresholds are undefined.

The repeat block agreed on both disposition and catch on 12/12 trials for each policy. All 24 unedited proposals passed the routine screen and were reference-clean. The unedited false HOLD counts were 4 for S, 0 for C and 0 for R. There were 3 council abstentions. Unedited fault sensitivity was unmeasured because there were no faulty reports in that block.

The verified schedule used 456 hosted attempts and 240 numerical solves. Total measured spend through scoring and release was 4844.558500 wall seconds and 182.921875 local CPU seconds against binding totals of 11624.967007 and 370.019531 seconds. The zero-call assembly stage used 0.123789700 wall seconds against its 0.023939100-second stage cap, an excess of 0.099850600 seconds. The local deviation was recorded before isolated scoring and the binding plan held. [Tier 1 numeric results](results/full.json) ? [Stage and cost records](runs/full/summary.json) ? [Scenario table](runs/full/case_mix_scenarios.jsonl)

## Tier 2 saved-call continuation

Ran `python -u operator_collection.py full --tier 2` against the existing amended collection. At restart, the saved streams reconciled 270 primary trials, 1,176 logical slots, and 1,192 physical attempts. All 16 authorized Terra redispatches were already recorded. The resume used the saved receipt for the next report and continued the 72 outstanding review slots in their frozen order. It reused the existing development, dry-run, Tier 1 and saved Tier 2 records. The aggregate approval and attempt caps were checked before resuming.

The runner sealed Tier 2 before isolated scoring. Ran `python -u operator_experiment.py publish` and verified both full descriptor commands, the scoring entry points, and the release archives. The published descriptors route full verification to the sealed amended runs. The original descriptors are retained and verified against their freezes.

## Amended live outcomes

### Tier 1

24 fixtures supplied 72 routine-eligible primary reports. [Numeric results](results/full.json) · [Full analysis](runs/full/summary.json)

| Policy or member | Verified catches / faults | Faulty releases | Clean HOLDs | Triage reports | Forwarded IDs | Abstentions | Triage with zero IDs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| S | 48/48 | 0/48 | 4/24 | 52 | 52 | 0 | 0 |
| Astra | 48/48 | 0/48 | 0/24 | 48 | 48 | 0 | 0 |
| Terra | 48/48 | 0/48 | 1/24 | 53 | 49 | 4 | 4 |
| C | 48/48 | 0/48 | 0/24 | 48 | 48 | 0 | 0 |
| R | 48/48 | 0/48 | 0/24 | 48 | 48 | 0 | 0 |

Observed solo catch leader(s) in this tier were S, Astra, Terra.

| Contrast | Second only | First only | Net catches per 100 screened | Paired 95% interval | Directional upper bound |
| --- | ---: | ---: | ---: | ---: | ---: |
| C minus S | 0 | 0 | 0.000 | [0.000, 0.000] | 7.823 |
| S minus C | 0 | 0 | 0.000 | [0.000, 0.000] | 7.823 |
| R minus S | 0 | 0 | 0.000 | [0.000, 0.000] | 7.823 |
| S minus R | 0 | 0 | 0.000 | [0.000, 0.000] | 7.823 |
| R minus C | 0 | 0 | 0.000 | [0.000, 0.000] | 7.823 |
| C minus R | 0 | 0 | 0.000 | [0.000, 0.000] | 7.823 |
| C minus Astra | 0 | 0 | 0.000 | [0.000, 0.000] | 7.823 |
| C minus Terra | 0 | 0 | 0.000 | [0.000, 0.000] | 7.823 |

Faulty releases on falsely passing claims were S 0/24, C 0/24, R 0/24. Shared false accusations occurred on 0/24 clean and 0/48 faulty reports. An added council member named a consequential claim the council omitted on 0/48 faulty reports.

R forwarded the checked claim on 24/24 consequential discrepancies. Following a matching receipt on an uncovered fault, R caught 24/24 and released 0/24.

| Policy | Mean review wall seconds | Mean local CPU seconds | Mean hosted attempts | Attempts with token telemetry |
| --- | ---: | ---: | ---: | ---: |
| S | 11.845 | 0.352 | 1.000 | 72/72 |
| C | 28.778 | 1.031 | 3.000 | 216/216 |
| R | 7.834 | 0.342 | 1.000 | 72/72 |

C versus S changed catches per 100 screened by 0.000 (paired 95% interval [0.000, 0.000]) and sequential review wall minutes per report by 0.282.
R versus S changed catches per 100 screened by 0.000 (paired 95% interval [0.000, 0.000]) and sequential review wall minutes per report by -0.067.
The automated crossover and replay authoring thresholds for the designed mixture are undefined because at least one incremental catch yield was nonpositive.
The two-upgrade authoring threshold is undefined across all 25 prespecified mixes.

Collection and post-collection work used 456 physical hosted attempts, 240 solves, 4844.558500 sequential wall seconds and 182.921875 local CPU seconds. The binding wall and CPU totals were 11624.967007 and 370.019531 seconds, respectively.
Before scoring, zero-call assembly recorded 0.123790 wall seconds against a 0.023939-second stage cap, an excess of 0.099851 seconds.
Before scoring, zero-call assembly recorded 0.109375 local CPU seconds against a 0.035156-second stage cap, an excess of 0.074219 seconds.

[Twenty-five case mixes and conditional thresholds](runs/full/case_mix_scenarios.jsonl) · [Break-even plot](runs/full/break_even.svg) · [Automated spend](runs/full/operator_spend.json)

### Tier 2

96 fixtures supplied 288 routine-eligible primary reports. [Numeric results](tier2/calibration2/results/full.json) · [Full analysis](tier2/calibration2/runs/full/summary.json)

| Policy or member | Verified catches / faults | Faulty releases | Clean HOLDs | Triage reports | Forwarded IDs | Abstentions | Triage with zero IDs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| S | 94/192 | 60/192 | 14/96 | 151 | 124 | 27 | 27 |
| Astra | 126/192 | 38/192 | 12/96 | 171 | 153 | 18 | 18 |
| Terra | 0/192 | 98/192 | 4/96 | 136 | 12 | 124 | 124 |
| C | 87/192 | 56/192 | 2/96 | 154 | 119 | 62 | 62 |
| R | 123/192 | 50/192 | 12/96 | 156 | 152 | 4 | 4 |

Observed solo catch leader(s) in this tier were Astra.

| Contrast | Second only | First only | Net catches per 100 screened | Paired 95% interval | Directional upper bound |
| --- | ---: | ---: | ---: | ---: | ---: |
| C minus S | 10 | 17 | -2.431 | [-5.903, 1.042] | 1.042 |
| S minus C | 17 | 10 | 2.431 | [-1.042, 5.903] | 5.903 |
| R minus S | 50 | 21 | 10.069 | [4.861, 15.278] | 15.278 |
| S minus R | 21 | 50 | -10.069 | [-15.278, -4.861] | -4.861 |
| R minus C | 61 | 25 | 12.500 | [7.292, 18.056] | 18.056 |
| C minus R | 25 | 61 | -12.500 | [-18.056, -7.292] | -7.292 |
| C minus Astra | 9 | 48 | -13.542 | [-18.056, -9.028] | -9.028 |
| C minus Terra | 87 | 0 | 30.208 | [25.694, 34.722] | 34.722 |

| R minus C stratum | Faulty reports | R only | C only | Difference per 100 | Paired 95% interval |
| --- | ---: | ---: | ---: | ---: | ---: |
| Covered | 96 | 41 | 0 | 42.708 | [33.333, 53.125] |
| Uncovered | 96 | 20 | 25 | -5.208 | [-18.750, 8.333] |

The covered-minus-uncovered difference was 47.917 percentage points (paired 95% interval [31.250, 64.583]). Across 96 fixtures the differences were positive on 43, negative on 10, and zero on 43. The covered R minus S estimate was 32.292 catches per 100 covered faults (paired 95% interval [22.917, 41.667]).
There were zero C-only catches across 96 covered faults. The covered C minus R paired interval was [-53.125, -33.333] catches per 100 covered faults. The one-sided zero-event bound was 3.072 per 100 covered faults.
Both prespecified lower limits exceeded zero, supporting the coverage claim for the retained mechanism.

Faulty releases on falsely passing claims were S 22/96, C 22/96, R 21/96. Shared false accusations occurred on 1/96 clean and 1/192 faulty reports. An added council member named a consequential claim the council omitted on 48/192 faulty reports.

R forwarded the checked claim on 96/96 consequential discrepancies. Following a matching receipt on an uncovered fault, R caught 27/96 and released 50/96.

| Policy | Mean review wall seconds | Mean local CPU seconds | Mean hosted attempts | Attempts with token telemetry |
| --- | ---: | ---: | ---: | ---: |
| S | 32.275 | 0.375 | 1.000 | 285/288 |
| C | 68.374 | 1.239 | 3.056 | 862/880 |
| R | 17.064 | 0.368 | 1.000 | 288/288 |

C versus S changed catches per 100 screened by -2.431 (paired 95% interval [-5.903, 1.042]) and sequential review wall minutes per report by 0.602.
R versus S changed catches per 100 screened by 10.069 (paired 95% interval [4.861, 15.278]) and sequential review wall minutes per report by -0.254.
At 100 reports with startup alone, R changed effort per additional catch by -2.518 wall minutes, -0.001 CPU minutes and 0.000 hosted calls.
The automated crossover and replay authoring thresholds for the designed mixture are undefined because at least one incremental catch yield was nonpositive.
The two-upgrade authoring threshold is undefined across all 25 prespecified mixes.

Collection and post-collection work used 1264 physical hosted attempts, 864 solves, 26698.570412 sequential wall seconds and 564.703125 local CPU seconds. The binding wall and CPU totals were 60823.063542 and 9462.257812 seconds, respectively.
Before scoring, zero-call assembly recorded 0.602496 wall seconds against a 0.036779-second stage cap, an excess of 0.565717 seconds.
Before scoring, zero-call assembly recorded 0.468750 local CPU seconds against a 0.023438-second stage cap, an excess of 0.445312 seconds.

[Twenty-five case mixes and conditional thresholds](tier2/calibration2/runs/full/case_mix_scenarios.jsonl) · [Break-even plot](tier2/calibration2/runs/full/break_even.svg) · [Automated spend](tier2/calibration2/runs/full/operator_spend.json)

### Combined study accounting

The persisted ledgers record 1788 hosted attempts including both tiers, development, and the authorized recovery work. Token telemetry was returned on 1769 attempts. [Stage-by-stage study spend](results/study_spend.json)
