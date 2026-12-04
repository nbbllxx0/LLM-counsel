# Numerical Replay and Majority Voting in Language-Model Review of Structural Calculation Reports

Study archive for the paper by Shaoliang Yang and Jun Wang.

Preprint: [arXiv:2612.06170](https://arxiv.org/abs/2612.06170) (https://doi.org/10.48550/arXiv.2612.06170)

## Contents

| Folder | What it holds |
| --- | --- |
| [`study/`](study) | Experiment code, fixture briefs, frozen report packets, claim labels, saved reviewer outputs and scored results |
| [`study/runs/full`](study/runs/full) | Standard-fault collection: manifest, sealed predictions, scored records and summary |
| [`study/tier2/calibration2/runs/full`](study/tier2/calibration2/runs/full) | Hard-fault collection, with the complete replay receipts in the sealed predictions and scored records |
| [`study/RELEASE_MANIFEST.md`](study/RELEASE_MANIFEST.md) | How to read the records, receipt provenance and the paired catch counts |
| [`revisions/`](revisions) | Two analyses computed from the stored hard-fault records without model calls |
| [`figures/`](figures) | Script and data paths that reproduce the result figures, and the rendered figures |

## Reproducing the figures

```
pip install matplotlib numpy
python figures/make_figures.py
```

The script reads only the saved records in `study/` and `revisions/` and writes the figures next to itself.
The workflow diagram (Figure 1) is included as a rendered PDF and PNG only.

## Rerunning the study

The solver dependencies are in [`study/requirements.txt`](study/requirements.txt) (Python 3.11, OpenSeesPy 3.7.0).
The reviewer calls used the Codex CLI with the model identifiers recorded in
[`study/runs/dev/model_verification.jsonl`](study/runs/dev/model_verification.jsonl).
A new collection with hosted models will not reproduce the saved outputs exactly; the analyses
and figures are reproduced from the saved outputs.

Not included: the local Codex installation and state, the bundled Codex model catalog, vendored
solver wheels, and the records of an earlier collection that was withdrawn before the study
was frozen.

## Licence

The source code is released under the [MIT License](LICENSE). The data, records and figures are
released under [CC BY 4.0](LICENSE-DATA); please cite the paper when you use them.

## Citation

```bibtex
@misc{yang2026replay,
  title         = {Numerical Replay and Majority Voting in Language-Model Review of Structural Calculation Reports},
  author        = {Yang, Shaoliang and Wang, Jun},
  year          = {2026},
  eprint        = {2612.06170},
  archivePrefix = {arXiv},
  primaryClass  = {cs.CE},
  doi           = {10.48550/arXiv.2612.06170}
}
```
