"""Evaluate saved Nezha case exports through RootSight. Never executes Nezha."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
from statistics import mean, stdev
import sys
from time import perf_counter

from adapters.nezha_to_use import build_nezha_use, generate_nezha_use
from transformations.use_to_seg import generate_seg
from evaluation.validators.api import validate_raw, validate_seg, validate_visual


def now():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def fingerprint(path):
    content = path.read_bytes()
    return {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}


def passed(report):
    return report["status"]["overall_status"] == "PASS"


def robustness(raw, use, seg, paths):
    results = []
    for name, change in [
        ("missing_patterns_collection", lambda x: x.pop("patterns")),
        ("missing_required_pod", lambda x: x["patterns"][0]["native"].pop("pod")),
        ("conflicting_list_position", lambda x: x["patterns"][1].update(position=1)),
    ]:
        if (name == "missing_required_pod" and not raw["patterns"]) or (
                name == "conflicting_list_position" and len(raw["patterns"]) < 2):
            results.append({"probe": name, "status": "NOT APPLICABLE"})
            continue
        variant = deepcopy(raw)
        change(variant)
        try:
            build_nezha_use(variant)
        except ValueError as exc:
            results.append({"probe": name, "expected": "adapter rejects", "status": "PASS", "observed": str(exc)})
        else:
            results.append({"probe": name, "expected": "adapter rejects", "status": "FAIL", "observed": "adapter accepted"})
    variant = deepcopy(raw)
    variant["patterns"] = []
    candidate = build_nezha_use(variant)
    report = validate_raw("nezha", variant, candidate, paths[0], paths[1], None)
    results.append({"probe": "explicit_empty_patterns", "expected": "valid context without candidates",
                    "observed": report["status"]["overall_status"], "status": "PASS" if passed(report) else "FAIL"})
    if use["relationships"]:
        candidate = deepcopy(use)
        candidate["relationships"][0]["target"] = "missing_entity_for_probe"
        report = validate_seg(candidate, seg, paths[1], paths[2], None)
        detected = any(row["dimension"] == "references" and row["path"] == "USE.relationships[0].target"
                       for row in report["findings"])
        results.append({"probe": "dangling_use_relationship", "expected": "validator flags dangling target",
                        "observed": report["status"]["overall_status"], "status": "PASS" if detected else "FAIL"})
    else:
        results.append({"probe": "dangling_use_relationship", "status": "NOT APPLICABLE"})
    return results


def run(source, manifest, root, build_timeline, probes):
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%fZ")
    folder = root / ("nezha_" + source.stem) / "nezha" / run_id
    folder.mkdir(parents=True, exist_ok=False)
    paths = [folder / name for name in ("raw.json", "use.json", "seg.json")]
    raw_path, use_path, seg_path = paths
    timing = {}
    metadata = {"run_id": run_id, "started_at_utc": now(), "source_mode": "saved_nezha_export",
                "source_raw_path": str(source), "method": "Nezha", "python_version": sys.version,
                "platform": platform.platform(), "timings_seconds": timing, "status": "ERROR"}
    try:
        shutil.copyfile(source, raw_path)
        raw = read(raw_path)
        if manifest:
            shutil.copyfile(manifest, folder / "source_manifest.json")
            m = read(folder / "source_manifest.json")
            row = next((r for r in m["cases"] if r["file"] == source.name), None)
            if (row is None or row["namespace"] != raw["namespace"]
                    or row["pattern_count"] != len(raw["patterns"])
                    or row["abnormal_window_time"] != raw["context"]["abnormal_window_time"]):
                raise ValueError("Case does not match the manifest entry")
            metadata["native_run_status"] = m["status"]
        metadata["native_case_index"] = raw["case_index"]
        metadata["namespace"] = raw["namespace"]
        metadata["native_window_label"] = raw["context"]["abnormal_window_time"]
        metadata["model_execution_seconds"] = None
        metadata["relative_overhead_percent"] = None
        t = perf_counter()
        generate_nezha_use(input_path=raw_path, output_path=use_path)
        timing["evidence_preparation"] = perf_counter() - t
        t = perf_counter()
        generate_seg(input_path=use_path, output_path=seg_path)
        timing["explanation_modelling"] = perf_counter() - t
        timing["transformation_total"] = timing["evidence_preparation"] + timing["explanation_modelling"]
        use, seg = read(use_path), read(seg_path)
        metadata["counts"] = {"raw_patterns": len(raw["patterns"]), "use_candidates": len(use["root_causes"]),
                              "use_relationships": len(use["relationships"]), "use_evidence": len(use["evidence"]),
                              "seg_nodes": len(seg["nodes"]), "seg_edges": len(seg["edges"]),
                              "seg_evidence_links": len(seg["evidence_links"]),
                              "seg_timeline_events": len(seg["attributes"]["timeline_events"])}
        reports = [
            validate_raw("nezha", raw, use, raw_path, use_path, timing["evidence_preparation"]),
            validate_seg(use, seg, use_path, seg_path, timing["explanation_modelling"]),
        ]
        for stage, report in zip(("raw_to_use", "use_to_seg"), reports):
            save(folder / "validation" / (stage + "_validation.json"), report)
        visual = {"status": "NOT RUN", "reason": "Timeline check explicitly disabled"}
        if build_timeline is not None:
            t = perf_counter()
            figure = build_timeline(seg)
            timing["timeline_figure_preparation"] = perf_counter() - t
            timing["measured_processing_total"] = timing["transformation_total"] + timing["timeline_figure_preparation"]
            if figure is not None:
                (folder / "timeline_figure.json").write_text(figure.to_json(), encoding="utf-8")
            visual = validate_visual(seg, figure)
        save(folder / "validation" / "visual_preparation.json", visual)
        if probes:
            outcomes = robustness(raw, use, seg, paths)
            save(folder / "validation" / "robustness.json", outcomes)
            metadata["robustness_status"] = "FAIL" if any(row["status"] == "FAIL" for row in outcomes) else "PASS"
        metadata["stage_status"] = {"raw_to_use": reports[0]["status"]["overall_status"],
                                    "use_to_seg": reports[1]["status"]["overall_status"],
                                    "timeline": visual["status"]}
        metadata["status"] = ("FAIL" if not all(map(passed, reports)) or visual["status"] == "FAIL"
                              else "PASS" if visual["status"] == "PASS" else "TRANSFORMATIONS PASS")
    except Exception as exc:
        metadata["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        metadata["finished_at_utc"] = now()
        metadata["artifacts"] = {str(p.relative_to(folder)): fingerprint(p)
                                 for p in sorted(folder.rglob("*")) if p.is_file()}
        save(folder / "metadata.json", metadata)
        print(f'{metadata["status"]}: {folder}')
    return {"folder": str(folder), **metadata}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--raw", type=Path, help="One case_NNNN.json export")
    group.add_argument("--export-dir", type=Path, help="Directory containing case exports")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent / "experiments")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--robustness", action="store_true", help="Run separate controlled input probes")
    parser.add_argument("--skip-timeline", action="store_true", help="Record timeline NOT RUN")
    args = parser.parse_args()
    sources = [args.raw] if args.raw else sorted(args.export_dir.glob("case_*.json"))
    sources = [p.resolve() for p in sources if re.fullmatch(r"case_\d+\.json", p.name) and p.is_file()]
    if args.repeat < 1 or not sources:
        parser.error("Supply case_NNNN.json exports and a positive repetition count.")
    build_timeline = None
    if not args.skip_timeline:
        from visualisation.visual_analytics import VisualAnalyticsLayer
        build_timeline = VisualAnalyticsLayer.build_timeline_figure
    batch = []
    for source in sources:
        manifest = source.parent / "manifest.json"
        runs = [run(source, manifest if manifest.is_file() else None,
                    args.output_dir.resolve(), build_timeline, args.robustness and i == 0)
                for i in range(args.repeat)]
        successful = [r for r in runs if r["status"] in {"PASS", "TRANSFORMATIONS PASS"}]
        keys = sorted({k for r in successful for k in r["timings_seconds"]})
        summary = {}
        for key in keys:
            times = [r["timings_seconds"][key] for r in successful if key in r["timings_seconds"]]
            summary[key] = {"n": len(times), "mean": mean(times), "sample_sd": stdev(times) if len(times) > 1 else None}
        batch.append({"source": str(source), "runs": [
            {"folder": r["folder"], "status": r["status"], "stage_status": r.get("stage_status"),
             "error": r.get("error"), "robustness_status": r.get("robustness_status")} for r in runs], "successful_timings_seconds": summary})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%fZ")
    summary_path = args.output_dir / "nezha_batches" / (stamp + ".json")
    save(summary_path, {"cases": batch, "timing_boundary": "Adaptation and SEG include JSON I/O. Timeline measures the figure builder only. Totals exclude validation, browser rendering and native RCA."})
    print(f"Batch summary: {summary_path}")
    return int(any(r["status"] in {"FAIL", "ERROR"} or r["robustness_status"] == "FAIL" for case in batch for r in case["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
