"""Verify empty and dangling evidence references in synthetic USE copies.

Run from the RootSight project root:
    python -m evaluation.validators.verify_evidence_refs --model tracediag

Each control starts from the USE pilot selected in the EQ2 manifest. The validator must
accept an empty evidence list and explicitly reject a dangling reference.
"""

import argparse
import hashlib
import json
from copy import deepcopy
from pathlib import Path
from tempfile import mkdtemp

from transformations.use_to_seg import build_seg

from .validate_use_to_seg import validate_use_to_seg
from .verify_null_score import save

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = Path(__file__).with_name("eq2-case-manifest.json")
MODELS = ("tracediag", "slim", "nezha", "causelens")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=str.lower, choices=MODELS)
    parser.add_argument("--input", type=Path, help="Override the manifest-selected pilot USE path")
    args = parser.parse_args()
    source = args.input
    try:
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
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(f"Could not load the pilot USE input: {error}")
    method = use["metadata"]["source_method"]
    if args.model not in method.casefold():
        parser.error(f"Requested {args.model}, but input declares {method}.")
    selection = next(
        ((key, i) for key in ("relationships", "events")
         for i, record in enumerate(use[key]) if record.get("evidence_ids")),
        None,
    )
    if selection is None:
        parser.error("The input has no relationship or event with evidence to use as a control.")
    key, index = selection

    output = PROJECT_ROOT / "evaluation" / "evaluation-results" / "eq2" / "evidence-references"
    output.mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix=f"{args.model}-", dir=output))
    known_ids = {record["id"] for record in use["evidence"]}
    missing_id = "synthetic_missing_evidence"
    while missing_id in known_ids:
        missing_id += "_"

    checks = {}
    for name, refs in (("empty", []), ("dangling", [missing_id])):
        control = deepcopy(use)
        control[key][index]["evidence_ids"] = refs
        seg = build_seg(control)
        run_folder = folder / name
        run_folder.mkdir()
        use_path, seg_path = run_folder / "use.json", run_folder / "seg.json"
        save(use_path, control)
        save(seg_path, seg)
        report = validate_use_to_seg(control, seg, use_path, seg_path, None)
        save(run_folder / "validation.json", report)
        status = report["status"]["overall_status"]

        if name == "empty":
            if key == "relationships":
                records = [seg["edges"][index], seg["attributes"]["relationships"][index]]
            else:
                event_id = control[key][index]["id"]
                records = [r for r in seg["attributes"]["timeline_events"] if r["event_id"] == event_id]
            checks["empty_list_preserved_and_accepted"] = (
                status == "PASS" and bool(records)
                and all(record.get("evidence_ids") == [] for record in records)
            )
        else:
            path = f"USE.{key}[{index}].evidence_ids"
            checks["dangling_reference_rejected"] = status == "FAIL" and any(
                item["path"] == path and item["match"] is False
                for item in report["validation"]["references"]["details"]
            )

    passed = all(checks.values())
    save(folder / "control.json", {
        "model": method, "source_use": str(source.resolve()),
        "source_record": f"{key}[{index}]", "checks": checks,
        "status": "PASS" if passed else "FAIL",
    })
    print(f"Model: {method} | USE input: {source.resolve()} | Record: {key}[{index}]")
    for name, ok in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}: {name.replace('_', ' ')}")
    print(f"Evidence: {folder}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
