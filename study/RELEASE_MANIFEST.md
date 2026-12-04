# Held-out structural report review records

The standard-fault collection is in [`runs/full`](runs/full). The hard-fault collection is in [`tier2/calibration2/runs/full`](tier2/calibration2/runs/full). Each directory has its own manifest, predictions, scored rows and summary. The primary analysis uses first trials. The standard collection also has the separately sealed repeat and unedited blocks.

## Hard-tier replay receipts

For the 288 hard-tier first trials, use the `receipt` and `replay_failure` fields in [sealed predictions](tier2/calibration2/runs/full/predictions.jsonl), keyed by `(id, trial)`. The same 288 field pairs appear in the [scored records](tier2/calibration2/runs/full/results.jsonl). The [collection manifest](tier2/calibration2/runs/full/manifest.json) pins the predictions and the [scoring record](tier2/calibration2/runs/full/scored.json) pins the scored rows.

The [receipt sidecar](tier2/calibration2/runs/full/receipts.jsonl) was appended as the continuation generated new receipts. Its 263 unique records match the sealed predictions. The other 25 receipts came from the earlier portion of the same collection. The continuation retained 24 receipts from the [saved predictions](tier2/calibration2/runs/full-cap-stop/mandatory/predictions.jsonl) and recovered the receipt for the interrupted report from an identical-input dry replay because the successful live replay output had been lost. The [recovery record](tier2/calibration2/runs/full/recovery.json) and `continue_tier_two` in [operator_collection.py](operator_collection.py) document that provenance. Use the complete embedded fields for coverage counts and crosses with verdicts.

## Hard-tier paired catch counts

The named counts below were reconstructed from the `outcomes` catch indicators on the faulty first trials. The signed difference is the first named policy's unique catches less the second's, divided by the stated denominator. For the contrasts below, the serialized `cells_faulty.second_only` field in the [sealed summary](tier2/calibration2/runs/full/summary.json) holds the **first-named** policy's unique catches. The `cells_faulty.first_only` field holds the **second-named** policy's unique catches. The signed estimates and both manuscript counts agree with the scored rows.

| Faults | Contrast | Unique to the replay-assisted verifier | Unique to the council | Unique to the single verifier |
| --- | --- | ---: | ---: | ---: |
| Checked, 96 | Replay-assisted verifier minus council | 41 | 0 | |
| Unchecked, 96 | Replay-assisted verifier minus council | 20 | 25 | |
| All, 192 | Replay-assisted verifier minus council | 61 | 25 | |
| Checked, 96 | Replay-assisted verifier minus single verifier | 31 | | 0 |
| Unchecked, 96 | Replay-assisted verifier minus single verifier | 19 | | 21 |
| All, 192 | Replay-assisted verifier minus single verifier | 50 | | 21 |
| Checked, 96 | Council minus single verifier | | 1 | 11 |
| Unchecked, 96 | Council minus single verifier | | 9 | 6 |
| All, 192 | Council minus single verifier | | 10 | 17 |

For differences per screened report, the overall denominator is 288, which includes clean reports. The coverage interaction pairs the checked and unchecked differences on the same 96 fixtures.

## CAE-Bench reference

The README saved when the CAE-Bench citation was checked matches the text of the README at commit `b4255d4e825503cab556e4086c394600a2c64533`. The paper cites the benchmark for its description of replaying extraction commands and checking the resulting evidence against numerical tolerances. [Immutable CAE-Bench README](https://github.com/svd-ai-lab/cae-bench/blob/b4255d4e825503cab556e4086c394600a2c64533/README.md)
