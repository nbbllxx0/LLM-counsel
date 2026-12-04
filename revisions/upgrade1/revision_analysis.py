"""Reproduce the Tier 2 unchecked-fault false-release contrasts for B11."""

from hashlib import sha256

from runtime import ROOT, encode, load_rows, save, strict_json
from scorer import BOOT_DRAWS, Bootstrap, replay_table, stratum


def read_scored_tier2():
    collection = ROOT / "tier2" / "calibration2" / "runs" / "full"
    seal = strict_json((collection / "scored.json").read_text(encoding="utf-8"))
    if seal["tier"] != 2 or seal["stub"]:
        raise ValueError("B11 requires the scored live Tier 2 collection")
    for filename, key in (
        ("summary.json", "summary_sha256"),
        ("results.jsonl", "results_sha256"),
    ):
        if sha256((collection / filename).read_bytes()).hexdigest() != seal[key]:
            raise ValueError(f"Scoring seal mismatch for {filename}")
    summary = strict_json((collection / "summary.json").read_text(encoding="utf-8"))
    return summary, load_rows(collection / "results.jsonl")


def unchecked_false_releases(summary, rows):
    primary = [row for row in rows if row["trial"] == 1 and row["schedule"] == "primary"]
    bootstrap = summary["bootstrap"]
    if bootstrap["draws"] != BOOT_DRAWS or len(primary) != 288:
        raise ValueError("Unexpected Tier 2 first-trial schedule or bootstrap configuration")
    boot = Bootstrap(primary, bootstrap["seed"])
    unchecked = [row for row in primary if row["class"] == "uncovered"]
    scored = stratum(unchecked, boot)
    if scored != summary["outcomes"]["uncovered"]:
        raise ValueError("Recomputed unchecked-fault stratum differs from the sealed summary")
    n = scored["denominators"]["faulty"]
    if n != len(unchecked) or n != len(boot.ids) or n != scored["fixtures"] or n != 96:
        raise ValueError("Expected one unchecked consequential fault per Tier 2 fixture")

    replay = replay_table(unchecked)
    matches = replay["uncovered_releases_after_match"]
    if (replay["failures"] or matches["denominator"] != n
            or matches != summary["replay"]["uncovered_releases_after_match"]):
        raise ValueError("Expected valid matching receipts throughout the unchecked stratum")

    releases = {arm: scored["policies"][arm]["false_release"] for arm in ("S", "C", "R")}
    metrics = {
        "Consequential false releases": releases["R"]["rate"],
        "bootstrap draws": BOOT_DRAWS,
    }
    for comparator in ("S", "C"):
        label = f"R minus {comparator}"
        comparison = scored["paired"][label]["faulty_release_transitions"]
        ci = comparison["difference_interval"]
        metrics.update({
            f"{label} false-release difference (percentage points)": 100 * comparison["difference"],
            f"{label} paired 95% lower limit (percentage points)": 100 * ci["low"],
            f"{label} paired 95% upper limit (percentage points)": 100 * ci["high"],
            f"R-only releases versus {comparator}": comparison["new"],
            f"{comparator}-only releases versus R": comparison["removed"],
            f"Both release in {label}": comparison["both"],
            f"Neither releases in {label}": comparison["neither"],
        })
    return {
        "metrics": metrics,
        "per_dataset": {
            "Tier 2 unchecked faults": {
                "fixtures": scored["fixtures"],
                "faulty reports": n,
                "reports with matching receipts": matches["denominator"],
                **{f"{arm} false releases": result["count"] for arm, result in releases.items()},
                **{f"{arm} false-release rate": result["rate"] for arm, result in releases.items()},
            },
        },
        "notes": (
            "Consequential false releases is the R rate on unchecked Tier 2 faults. "
            "Contrasts use the frozen paired percentile bootstrap over whole fixtures within family. "
            "A positive difference means more false releases under R. The R–S interval spans zero "
            "and the R–C interval is positive. All R receipts matched on these reports. "
            "The contrasts compare complete policies and cannot identify the effect of the matching cue. "
            "Reproduced against the sealed summary with zero model calls or solves. "
            "Per-report inputs are in results/revision_b11_observations.jsonl."
        ),
    }, unchecked


def main():
    summary, rows = read_scored_tier2()
    result, unchecked = unchecked_false_releases(summary, rows)
    out = ROOT / "results"
    observations = [
        {
            "id": row["id"],
            "fixture": row["fixture"],
            "family": row["family"],
            "trial": row["trial"],
            "receipt_status": row["receipt"]["status"],
            "false_release": {arm: row["outcomes"][arm]["false_release"] for arm in ("S", "C", "R")},
        }
        for row in unchecked
    ]
    (out / "revision_b11_observations.jsonl").write_text(
        "".join(encode(row) + "\n" for row in observations), encoding="utf-8", newline="\n"
    )
    save(out / "revision.json", {
        "B1b": {
            "metrics": {},
            "per_dataset": {},
            "notes": (
                "Optional receipt-cue control deferred to an author decision. Matched cue-only, "
                "status, numerical and misleading receipts would require new subject calls under "
                "a separately authorized design. B1 addresses attribution within the current design."
            ),
        },
        "B11": result,
        "B22": {
            "metrics": {},
            "per_dataset": {},
            "notes": (
                "Out of the fixed design. A homogeneous council of three samples from the strongest "
                "model would require a new roster and subject calls. B3 scopes the comparison to "
                "the tested heterogeneous council."
            ),
        },
    })


if __name__ == "__main__":
    main()
