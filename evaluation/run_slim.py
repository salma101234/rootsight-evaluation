"""Run one SLIM inspired case and freeze its detailed evaluation artifacts.

From the project root:
    python -m evaluation.run_slim
    python -m evaluation.run_slim --case-dir "<RCAEval case folder>"
    python -m evaluation.run_slim --raw outputs/raw/slim_output.json

The existing SLIM validators are called as read only functions on this run's
artifacts. Their main() entry points are deliberately not called because they
regenerate outputs at fixed paths and update separate CSV files.
"""

import argparse
import hashlib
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

from adapters.slim_to_use import generate_slim_use
from evaluation.validators.api import validate_raw, validate_seg, validate_visual
from runners.slim_runner import run_slim
from transformations.use_to_seg import generate_seg
from utils.config import get_dataset_path


def read_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def commit():
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                            capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def raw_report(raw, raw_path, run_id, mode, source, runtime, dataset_path):
    ranked = raw.get("ranked_root_causes", [])
    scenario = raw.get("scenario", "")
    service, _, fault = scenario.split("/", 1)[0].rpartition("_")
    faulty = service if fault in {"cpu", "delay", "disk", "loss", "mem", "socket"} else None
    match = next((row for row in ranked if row.get("service") == faulty), None)
    return {
        "run_id": run_id,
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "method": raw.get("method"),
        "implementation_type": raw.get("implementation_type"),
        "scenario": scenario,
        "dataset_path": str(dataset_path) if dataset_path is not None else None,
        "input_modality": raw.get("input_modality"),
        "ranking_basis": raw.get("ranking_basis"),
        "known_faulty_service": faulty,
        "known_faulty_service_rank": match.get("rank") if match else None,
        "top_candidate": ranked[0].get("service") if ranked else None,
        "top_score": ranked[0].get("score") if ranked else None,
        "candidate_count": len(ranked),
        "raw_output_list_counts": {"ranked_root_causes": len(ranked),
                                   "triggered_rules": len(raw.get("triggered_rules", []))},
        "runner_runtime_seconds": runtime,
        "source_mode": mode,
        "source_raw_path": str(source) if source else None,
        "raw_json_size_bytes": raw_path.stat().st_size,
        "frozen_raw_output_path": "raw.json",
        "raw_sha256": sha256(raw_path),
        "score_semantics": raw.get("score_semantics"),
        "rule_generation": raw.get("rule_generation"),
        "python_version": sys.version,
        "platform": platform.platform(),
        "git_commit": commit(),
    }



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--raw", type=Path, help="Use existing raw output; model runtime is not measured")
    inputs.add_argument("--case-dir", type=Path, help="Run SLIM on an RCAEval case folder containing metrics.csv")
    args = parser.parse_args()

    source = args.raw.resolve() if args.raw is not None else None
    dataset_path = None
    if source is not None:
        if not source.is_file():
            parser.error(f"Raw JSON does not exist: {source}")
        raw_input = read_json(source)
        scenario = raw_input.get("scenario") if isinstance(raw_input, dict) else None
    else:
        dataset_path = Path(get_dataset_path() if args.case_dir is None else args.case_dir).resolve()
        if not (dataset_path / "metrics.csv").is_file():
            parser.error(f"metrics.csv not found: {dataset_path / 'metrics.csv'}")
        scenario = f"{dataset_path.parent.name}/{dataset_path.name}"

    parts = scenario.split("/") if isinstance(scenario, str) else []
    if len(parts) != 2 or any(
        not part or not all(char.isalnum() or char in "_-" for char in part)
        for part in parts
    ):
        parser.error("Expected a scenario in the form <fault_case>/<repeat>, such as checkoutservice_cpu/1")

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%fZ")
    folder = ROOT / "evaluation" / "experiments" / "_".join(parts) / "slim" / run_id
    folder.mkdir(parents=True, exist_ok=False)
    raw_path, use_path, seg_path = (folder / name for name in ("raw.json", "use.json", "seg.json"))
    metadata = {"run_id": run_id, "method": "SLIM-inspired", "scenario": scenario,
                "started_at_utc": datetime.now(timezone.utc).isoformat(),
                "source_mode": "existing_raw" if source is not None else "run_model", "status": "RUNNING",
                "timings_seconds": {}, "artifacts": {}}
    try:
        if source is not None:
            shutil.copyfile(source, raw_path)
            metadata["timings_seconds"]["model_execution"] = None
        else:
            start = perf_counter()
            run_slim(output_path=raw_path, case_dir=dataset_path)
            metadata["timings_seconds"]["model_execution"] = perf_counter() - start
        raw = read_json(raw_path)
        if raw.get("scenario") != scenario:
            raise ValueError(f"Expected scenario {scenario!r}; raw scenario is {raw.get('scenario')!r}")
        write_json(folder / "raw_metadata.json", raw_report(
            raw, raw_path, run_id, metadata["source_mode"], source,
            metadata["timings_seconds"]["model_execution"], dataset_path))

        start = perf_counter()
        generate_slim_use(input_path=raw_path, output_path=use_path)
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
        write_json(folder / "validation" / "visual_preparation.json", visual_report)

        start = perf_counter()
        use, seg = read_json(use_path), read_json(seg_path)
        reports = {
            "raw_to_use_validation.json": validate_raw(
                "slim", raw, use, raw_path, use_path, metadata["timings_seconds"]["evidence_preparation"]),
            "use_to_seg_validation.json": validate_seg(
                use, seg, use_path, seg_path, metadata["timings_seconds"]["explanation_modelling"]),
        }
        for name, report in reports.items():
            write_json(folder / "validation" / name, report)
        metadata["timings_seconds"]["validation"] = perf_counter() - start
        metadata["timings_seconds"]["transformation_total"] = sum(
            metadata["timings_seconds"][k] for k in ("evidence_preparation", "explanation_modelling"))
        metadata["timings_seconds"]["measured_processing_total"] = (
            metadata["timings_seconds"]["transformation_total"]
            + metadata["timings_seconds"]["timeline_figure_preparation"])
        metadata["status"] = "PASS" if (
            visual_report["status"] == "PASS" and
            all(report["status"]["overall_status"] == "PASS" for report in reports.values())
        ) else "FAIL"
    except Exception as exc:
        metadata["status"] = "ERROR"
        metadata["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        for path in folder.rglob("*"):
            if path.is_file() and path.name != "metadata.json":
                metadata["artifacts"][str(path.relative_to(folder))] = {
                    "sha256": sha256(path), "bytes": path.stat().st_size}
        metadata["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        write_json(folder / "metadata.json", metadata)
        print(f"Evaluation run: {folder}\nStatus: {metadata['status']}")
    return 0 if metadata["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
