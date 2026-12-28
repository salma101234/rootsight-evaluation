"""Validate the selected archived Raw/USE pairs and regenerate and validate SEG.

Run from the project root:
    python -m evaluation.validators.run_eq2
"""

import hashlib
import json
import platform
from pathlib import Path
from tempfile import mkdtemp
from time import perf_counter

from transformations import use_to_seg
from . import common, contracts, validate_raw_to_use, validate_use_to_seg
from .verify_null_score import save


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def report_summary(report):
    return {
        "status": report["status"]["overall_status"],
        "failed_checks": [
            {"group": group, "path": detail["path"]}
            for group, section in report["validation"].items()
            for detail in section.get("details", [])
            if detail.get("match") is False
        ],
    }


def main():
    evaluation_dir = Path(__file__).resolve().parents[1]
    output = evaluation_dir / "evaluation-results" / "eq2"
    output.mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="run-", dir=output))
    selection = read(Path(__file__).with_name("eq2-case-manifest.json"))
    modules = (use_to_seg, common, contracts, validate_raw_to_use, validate_use_to_seg)
    manifest = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "implementation": {
            Path(module.__file__).name: sha256(Path(module.__file__))
            for module in modules
        },
        "scope": "Archived RAW and USE checked against each other; SEG regenerated from archived USE.",
        "pilots": {},
    }
    passed = True

    for case in selection["cases"]:
        model, run_id = case["model"], case["run_id"]
        case_folder = folder / model / case["case"]
        case_folder.mkdir(parents=True)
        result = {
            "run_id": run_id,
            "raw_to_use": {"status": "NOT RUN"},
            "use_to_seg": {"status": "NOT RUN"},
        }
        manifest["pilots"][f"{model}/{case['case']}"] = result
        result["set"] = case["set"]
        try:
            use_path = Path(__file__).resolve().parents[2] / case["inputs"]["use.json"]["project_path"]
            raw_path = Path(__file__).resolve().parents[2] / case["inputs"]["raw.json"]["project_path"]
            for path in (raw_path, use_path):
                if sha256(path) != case["inputs"][path.name]["sha256"]:
                    raise ValueError(f"SHA256 mismatch: {path}")
            result["inputs"] = {
                path.name: {"path": str(path.resolve()), "sha256": sha256(path)}
                for path in (raw_path, use_path)
            }
            raw, use = read(raw_path), read(use_path)
        except (OSError, ValueError) as error:
            result["input_error"] = str(error)
        else:
            try:
                raw_report = validate_raw_to_use.validate_raw_to_use(
                    model, raw, use, raw_path, use_path, None
                )
                save(case_folder / "raw-to-use-validation.json", raw_report)
                result["raw_to_use"] = report_summary(raw_report)
            except Exception as error:
                result["raw_to_use"] = {"status": "ERROR", "error": repr(error)}
            try:
                start = perf_counter()
                seg = use_to_seg.build_seg(use)
                elapsed = perf_counter() - start
                seg_path = case_folder / "seg.json"
                save(seg_path, seg)
                seg_report = validate_use_to_seg.validate_use_to_seg(
                    use, seg, use_path, seg_path, elapsed
                )
                save(case_folder / "use-to-seg-validation.json", seg_report)
                result["use_to_seg"] = report_summary(seg_report)
            except Exception as error:
                result["use_to_seg"] = {"status": "ERROR", "error": repr(error)}

        raw_status = result["raw_to_use"]["status"]
        seg_status = result["use_to_seg"]["status"]
        passed &= raw_status == seg_status == "PASS"
        print(f"{model} ({run_id}) | Raw to USE: {raw_status} | USE to SEG: {seg_status}")

    manifest["status"] = "PASS" if passed else "FAIL"
    save(folder / "manifest.json", manifest)
    print(f"Results: {folder}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
