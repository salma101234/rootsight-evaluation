"""Run and record one TraceDiag style RootSight evaluation without app.py.

From the project root:
    python -m evaluation.run_tracediag
    python -m evaluation.run_tracediag --raw outputs/raw/tracediag_output.json
    python -m evaluation.run_tracediag --case-dir "PATH/TO/RCAEval/data/re2-ob/currencyservice_cpu/1"
"""

import argparse
import hashlib
import inspect
import json
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.tracediag_to_use import generate_tracediag_use
from evaluation.validators.api import validate_raw, validate_seg, validate_visual
from runners.tracediag_runner import run_tracediag
from transformations.use_to_seg import generate_seg
from utils.config import get_dataset_path


def read_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_commit():
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT,
        capture_output=True, text=True, check=False
    )
    return result.stdout.strip() if result.returncode == 0 else None


def raw_metadata(raw_path, run_id, scenario, mode, runtime, source, dataset=None):
    raw = read_json(raw_path)
    ranked = raw.get("ranked_root_causes", [])
    raw_scenario = raw.get("scenario") or scenario
    case_name = raw_scenario.split("/", 1)[0]
    faulty = case_name.split("_cpu")[0] if "_cpu" in case_name else None
    match = next((row for row in ranked if row.get("service") == faulty), None)
    return {
        "run_id": run_id,
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "method": raw.get("method", "TraceDiag-style"),
        "implementation_type": "inspired",
        "scenario": raw.get("scenario", scenario),
        "dataset_path": str(dataset) if dataset is not None else None,
        "input_modality": "traces",
        "ranking_basis": raw.get("ranking_basis"),
        "known_faulty_service": faulty,
        "known_faulty_service_rank": match.get("rank") if match else None,
        "top_candidate": ranked[0].get("service") if ranked else None,
        "top_score": ranked[0].get("score") if ranked else None,
        "candidate_count": len(ranked),
        "raw_output_list_counts": {
            "ranked_root_causes": len(ranked),
            "causal_links": len(raw.get("causal_links", [])),
            "suspicious_spans": len(raw.get("suspicious_spans", [])),
        },
        "runner_runtime_seconds": runtime,
        "source_mode": mode,
        "source_raw_path": str(source) if source else None,
        "raw_json_size_bytes": raw_path.stat().st_size,
        "frozen_raw_output_path": "raw.json",
        "raw_sha256": digest(raw_path),
        "score_semantics": {
            "meaning": "Trace duration and error status based score as provided by TraceDiag-style runner",
            "cross_method_comparable": False,
        },
        "python_version": sys.version,
        "platform": platform.platform(),
        "git_commit": git_commit(),
    }



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--raw", type=Path, help="Evaluate an existing TraceDiag raw JSON")
    inputs.add_argument("--case-dir", type=Path, help="Run TraceDiag on this RCAEval case directory")
    parser.add_argument("--scenario", help="Optional experiment folder label for default or raw mode")
    args = parser.parse_args()

    dataset = None
    expected_scenario = None
    scenario = args.scenario or "checkoutservice_cpu_1"
    if args.raw:
        source_raw = args.raw.resolve()
        if not source_raw.is_file():
            parser.error(f"Raw JSON not found: {source_raw}")
        raw_scenario = read_json(source_raw).get("scenario")
        if args.scenario is None and isinstance(raw_scenario, str) and raw_scenario:
            scenario = raw_scenario.replace("/", "_").replace(chr(92), "_")
    elif args.case_dir:
        if args.scenario is not None:
            parser.error("--case-dir derives its scenario from the input folder")
        dataset = args.case_dir.resolve()
        if not dataset.is_dir():
            parser.error(f"RCAEval case folder not found: {dataset}")
        if "case_dir" not in inspect.signature(run_tracediag).parameters:
            parser.error(
                "Update runners/tracediag_runner.py: run_tracediag must accept case_dir "
                "and use it for its input reads and raw scenario label."
            )
        expected_scenario = f"{dataset.parent.name}/{dataset.name}"
        scenario = f"{dataset.parent.name}_{dataset.name}"
    else:
        dataset = get_dataset_path()

    if scenario in (".", "..") or any(c in scenario for c in '/\\:'):
        parser.error("The experiment folder label must be a single directory name.")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%fZ")
    folder = ROOT / "evaluation" / "experiments" / scenario / "tracediag" / run_id
    folder.mkdir(parents=True, exist_ok=False)
    raw_path, use_path, seg_path = (folder / name for name in ("raw.json", "use.json", "seg.json"))
    metadata = {"run_id": run_id, "scenario": scenario, "method": "TraceDiag-style",
                "started_at_utc": datetime.now(timezone.utc).isoformat(),
                "source_mode": "existing_raw" if args.raw else "run_model", "status": "RUNNING",
                "timings_seconds": {}, "artifacts": {}}
    try:
        source = None
        if args.raw:
            source = args.raw.resolve()
            if not source.is_file():
                raise FileNotFoundError(source)
            shutil.copyfile(source, raw_path)
            metadata["source_raw_path"] = str(source)
            metadata["timings_seconds"]["model_execution"] = None
        else:
            start = perf_counter()
            if args.case_dir:
                run_tracediag(output_path=raw_path, case_dir=dataset)
            else:
                run_tracediag(output_path=raw_path)
            metadata["timings_seconds"]["model_execution"] = perf_counter() - start

        if expected_scenario is not None:
            actual_scenario = read_json(raw_path).get("scenario")
            if actual_scenario != expected_scenario:
                raise ValueError(
                    f"TraceDiag raw scenario {actual_scenario!r} does not match "
                    f"the selected case {expected_scenario!r}"
                )

        save_json(folder / "raw_metadata.json", raw_metadata(
            raw_path, run_id, scenario, metadata["source_mode"],
            metadata["timings_seconds"]["model_execution"], source, dataset
        ))

        start = perf_counter()
        generate_tracediag_use(input_path=raw_path, output_path=use_path)
        metadata["timings_seconds"]["evidence_preparation"] = perf_counter() - start

        start = perf_counter()
        generate_seg(input_path=use_path, output_path=seg_path)
        metadata["timings_seconds"]["explanation_modelling"] = perf_counter() - start

        start = perf_counter()
        from visualisation.visual_analytics import VisualAnalyticsLayer
        figure = VisualAnalyticsLayer.build_timeline_figure(read_json(seg_path))
        if figure is not None:
            (folder / "timeline_figure.json").write_text(figure.to_json(), encoding="utf-8")
        metadata["timings_seconds"]["timeline_figure_preparation"] = perf_counter() - start

        visual_report = validate_visual(read_json(seg_path), figure)
        save_json(folder / "validation" / "visual_preparation.json", visual_report)

        start = perf_counter()
        reports = {
            "raw_to_use_validation.json": validate_raw(
                "tracediag", read_json(raw_path), read_json(use_path), raw_path, use_path,
                metadata["timings_seconds"]["evidence_preparation"]
            ),
            "use_to_seg_validation.json": validate_seg(
                read_json(use_path), read_json(seg_path), use_path, seg_path,
                metadata["timings_seconds"]["explanation_modelling"]
            ),
        }
        for name, report in reports.items():
            save_json(folder / "validation" / name, report)
        metadata["timings_seconds"]["validation"] = perf_counter() - start
        metadata["status"] = "PASS" if (
            visual_report["status"] == "PASS" and
            all(report["status"]["overall_status"] == "PASS" for report in reports.values())
        ) else "FAIL"
        metadata["timings_seconds"]["transformation_total"] = sum(
            metadata["timings_seconds"][key] for key in ("evidence_preparation", "explanation_modelling")
        )
        metadata["timings_seconds"]["measured_processing_total"] = (
            metadata["timings_seconds"]["transformation_total"]
            + metadata["timings_seconds"]["timeline_figure_preparation"]
        )
    except Exception as exc:
        metadata["status"] = "ERROR"
        metadata["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        for path in folder.rglob("*"):
            if path.is_file() and path.name != "metadata.json":
                metadata["artifacts"][str(path.relative_to(folder))] = {"sha256": digest(path), "bytes": path.stat().st_size}
        metadata["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        save_json(folder / "metadata.json", metadata)
        print(f"Evaluation run: {folder}\nStatus: {metadata['status']}")
    return 0 if metadata["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
