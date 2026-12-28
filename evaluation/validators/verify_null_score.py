"""Verify preservation of an unavailable finding score in USE to SEG.

From the RootSight project root:
    python -m evaluation.validators.verify_null_score --model tracediag

The script writes a synthetic USE copy, regenerated SEG, and validation
report to a new folder. It changes one finding score only.
"""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import mkdtemp

from .validate_use_to_seg import validate_use_to_seg
from transformations.use_to_seg import build_seg

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = Path(__file__).with_name("eq2-case-manifest.json")
# Retain the pilot mapping used by the other control scripts.
PILOTS = {
    "tracediag": "20261221_231018_447552Z",
    "slim": "20261221_231517_183923Z",
    "nezha": "20261222_215847_220507Z",
    "causelens": "20261222_215327_831185Z"
}


def save(path, data):
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=str.lower, choices=PILOTS)
    parser.add_argument("--input", type=Path, help="Override the manifest-selected pilot USE path")
    args = parser.parse_args()
    source = args.input
    if source is None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        matches = [
            case for case in manifest["cases"]
            if case["model"] == args.model and case["set"] == "pilot"
        ]
        if len(matches) != 1:
            parser.error(f"Expected one pilot for {args.model}; found {len(matches)}.")
        entry = matches[0]["inputs"]["use.json"]
        source = PROJECT_ROOT / entry["project_path"]
        payload = source.read_bytes()
        if hashlib.sha256(payload).hexdigest() != entry["sha256"]:
            parser.error(f"USE SHA-256 differs from the manifest: {source}")
    else:
        payload = source.read_bytes()

    use = json.loads(payload.decode("utf-8"))
    source_method = use["metadata"]["source_method"]
    if args.model not in source_method.casefold():
        parser.error(f"Requested {args.model}, but input declares {source_method}.")
    finding = next((f for f in use["root_causes"] if f.get("score") is not None), None)
    if finding is None:
        parser.error("The input must have at least one finding with a supplied score.")
    entity_id = finding["entity_id"]
    rank, original_score = finding["rank"], finding["score"]
    finding["score"] = None
    seg = build_seg(use)

    output = PROJECT_ROOT / "evaluation" / "evaluation-results" / "eq2" / "null-score"
    output.mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix=f"{args.model}-null-score-", dir=output))
    use_path, seg_path = folder / "use.json", folder / "seg.json"
    save(use_path, use)
    save(seg_path, seg)
    report = validate_use_to_seg(use, seg, use_path, seg_path, None)
    node = next((n for n in seg["nodes"] if n["id"] == entity_id), {})
    row = next(
        (r for r in seg["attributes"]["ranked_root_causes"] if r["entity_id"] == entity_id),
        {},
    )
    expected_role = "root_cause_candidate" if rank == 1 else "candidate"
    checks = {
        "node_score_is_null": "score" in node and node["score"] is None,
        "finding_score_is_null": "score" in row and row["score"] is None,
        "rank_preserved": "rank" in node and "rank" in row and node["rank"] == row["rank"] == rank,
        "candidate_role_preserved": node.get("role") == expected_role,
        "validator_passed": report["status"]["overall_status"] == "PASS",
    }
    passed = all(checks.values())
    save(folder / "validation.json", report)
    save(folder / "control.json", {
        "model": source_method,
        "source_use": str(source.resolve()),
        "entity_id": entity_id,
        "original_score": original_score,
        "rank": rank,
        "checks": checks,
        "status": "PASS" if passed else "FAIL",
    })
    print(f"Model: {source_method} | USE input: {source.resolve()}")
    print(f"{'PASS' if passed else 'FAIL'}: null score control for {entity_id}")
    print(f"Evidence: {folder}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
