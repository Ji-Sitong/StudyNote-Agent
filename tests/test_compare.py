import json

import pytest

from evals.compare import BASELINE, CANDIDATE, compare


def test_archive():
    original, revised, delta, bad = compare(BASELINE, CANDIDATE)
    assert len(original) == len(revised) == 42
    assert sum(row["passed"] for row in original.values()) == 19
    assert sum(row["passed"] for row in revised.values()) == 37
    assert delta[1] - delta[-1] == 18 and len(bad) == 5


@pytest.mark.parametrize("failure", ["duplicate", "label", "digest", "score"])
def test_reject_cross_dataset(tmp_path, failure):
    run = json.loads(CANDIDATE.read_bytes())
    case = next(r for r in run["rows"] if r["split"] == "holdout")
    if failure == "duplicate":
        run["rows"].append(case)
    elif failure == "label":
        case["category"] = "changed"
    elif failure == "digest":
        run["fixture_sha256"] = "different"
    else:
        case["passed"] = not case["passed"]
    file = tmp_path / "changed.json"
    file.write_text(json.dumps(run), encoding="utf8")
    with pytest.raises(ValueError):
        compare(BASELINE, file)
