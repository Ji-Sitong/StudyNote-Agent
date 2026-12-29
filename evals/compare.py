"""Review paired, archived study experiments with just Python's standard library."""

import argparse
import json
import math
import statistics
from collections import Counter
from pathlib import Path

LOGS = Path(__file__).resolve().parent / "results" / "study"
BASELINE = LOGS / "generative-all-da64d442.json"
CANDIDATE = LOGS / "planned-all-55e7d11d.json"


def load(file, split):
    run = json.loads(file.read_text(encoding="utf8"))
    subset = [x for x in run["rows"] if x["split"] == split]
    indexed = {row["case"]: row for row in subset}
    if not indexed or len(indexed) != len(subset):
        raise ValueError("Empty split or duplicate case IDs")
    for row in subset:
        expected = row["expected"]
        status = (
            ("draft" if row["category"] == "review" else "completed")
            if expected
            else "needs_input"
        )
        valid = (
            row["status"] == status
            and expected == row["cited"]
            and (
                row["term_present"] is True if expected else row["term_present"] is None
            )
        )
        if row["passed"] is not valid:
            raise ValueError("Inconsistent grade for " + row["case"])
    return run["fixture_sha256"], indexed


def compare(base, candidate, split="holdout"):
    left, a = load(base, split)
    right, b = load(candidate, split)
    if not left or left != right or a.keys() != b.keys():
        raise ValueError("Two runs must use the same fixtures and cases")
    changes = Counter()
    failures = []
    for key, old in a.items():
        new = b[key]
        if any(old[field] != new[field] for field in ("category", "expected")):
            raise ValueError("Different labels for " + key)
        changes[int(new["passed"]) - int(old["passed"])] += 1
        if not new["passed"]:
            if not new["expected"]:
                reason = (
                    "unsupported reply" if new["cited"] else "missing clarification"
                )
            elif not set(new["expected"]).issubset(new["retrieved"]):
                reason = "required source outside first retrieval"
            elif new["cited"] != new["expected"]:
                reason = "source mismatch after retrieval"
            else:
                reason = "status or term mismatch"
            failures.append((key, reason))
    return a, b, changes, failures


def summary(rows):
    elapsed = sorted(x["ms"] for x in rows.values())
    n = len(rows)
    passed = sum(row["passed"] for row in rows.values())
    median = statistics.median(elapsed)
    p95 = elapsed[math.ceil(0.95 * n) - 1]
    return f"{passed}/{n} ({passed / n:.1%})   P50 {median:g} ms   P95 {p95:g} ms"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", type=Path, default=BASELINE)
    p.add_argument("--candidate", type=Path, default=CANDIDATE)
    p.add_argument("--split", choices=("dev", "holdout"), default="holdout")
    args = p.parse_args()
    a, b, diff, failures = compare(args.base, args.candidate, args.split)
    print("Split", args.split)
    print(args.base.stem, summary(a))
    print(args.candidate.stem, summary(b))
    print(
        f"Paired cases   improved {diff[1]}   unchanged {diff[0]}   regressed {diff[-1]}"
    )
    for case, reason in failures:
        print(case, reason)


if __name__ == "__main__":
    main()
