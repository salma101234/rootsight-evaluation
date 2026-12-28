"""Rebuild experiment CSVs from a RootSight project or a saved evaluation ZIP."""
import argparse
import csv
import json
import re
from pathlib import Path
from zipfile import ZipFile


def obj(value):
    return value if isinstance(value, dict) else {}


def cols(prefix, data, keys):
    return {prefix + key: data.get(key) for key in keys.split()}


def report_fields(report):
    status = report.get("status")
    row = cols("", report, "validated_at_utc specification_version mapping_profile")
    row["overall_status"] = obj(status).get("overall_status", status if isinstance(status, str) else None)
    row.update(cols("", obj(report.get("summary")), "total_checks failed_checks advisory_checks advisory_findings"))
    row.update(cols("", obj(report.get("file_measurements")), "source_json_size_bytes target_json_size_bytes size_ratio_target_to_source source_sha256 target_sha256"))
    row.update(obj(report.get("performance")))
    row.update(cols("explanation_readiness_", obj(report.get("explanation_readiness")), "status reason"))
    for criterion, data in obj(report.get("criteria")).items():
        row.update(cols(criterion + "_", obj(data), "status total_checks failed_checks"))
    for dimension, data in obj(report.get("validation")).items():
        row.update(cols(dimension + "_", obj(data), "status expected_field_checks correct_field_checks failed_checks check_pass_rate"))
    return row


def build(names, read, month, output):
    names = set(names)
    metadatas = sorted(
        name for name in names if name.startswith("evaluation/experiments/")
        and name.endswith("/metadata.json")
        and name.split("/")[-2].startswith(month)
    )
    if not metadatas:
        raise ValueError(f"No saved run metadata matched {month!r}")

    def opened(path):
        return obj(json.loads(read(path))) if path in names else {}

    files = {name: [] for name in ("experiment_log.csv", "transformation_results.csv", "use_to_seg_results.csv")}
    for path in metadatas:
        folder = path.rsplit("/", 1)[0]
        run = opened(path)
        raw = opened(folder + "/raw_metadata.json")
        a = folder + "/validation/raw_to_use_validation.json"
        b = folder + "/validation/use_to_seg_validation.json"
        v = folder + "/validation/visual_preparation.json"
        a, b = (p if p in names else p.replace("_validation.json", ".json") for p in (a, b))
        ra, rb, visual = opened(a), opened(b), opened(v)
        scenario = ra.get("scenario") or rb.get("scenario") or raw.get("scenario") or run.get("scenario")
        key = {"run_id": run.get("run_id") or folder.split("/")[-1], "method": run.get("method"),
               "scenario": scenario, "run_path": folder}
        ar, br = report_fields(ra), report_fields(rb)
        for report_path, report, values, filename in (
            (a, ra, ar, "transformation_results.csv"), (b, rb, br, "use_to_seg_results.csv")
        ):
            files[filename].append({**key, "report_path": report_path if report_path in names else None,
                                     "report_present": report_path in names, "report_method": report.get("method"), **values})
        timings = obj(run.get("timings_seconds"))
        runtime = timings.get("model_execution", run.get("model_execution_seconds", raw.get("runner_runtime_seconds")))
        files["experiment_log.csv"].append({
            **key, "run_date_utc": folder.split("/")[-1][:8],
            "metadata_path": path, "raw_metadata_path": folder + "/raw_metadata.json" if raw else None,
            **cols("", run, "started_at_utc finished_at_utc status error source_mode dataset warmup namespace native_case_index native_window_label native_run_status record_number source_sha256 robustness_status relative_overhead_percent"),
            "source_path": run.get("source_path") or run.get("source_raw_path") or raw.get("source_raw_path"),
            **cols("", raw, "dataset_path input_modality known_faulty_service known_faulty_service_rank top_candidate top_score candidate_count raw_json_size_bytes raw_sha256 git_commit"),
            "raw_json_size_bytes": raw.get("raw_json_size_bytes", obj(ra.get("file_measurements")).get("source_json_size_bytes")),
            "runner_runtime_seconds": runtime, **{"seconds_" + k: val for k, val in timings.items()},
            **{"count_" + k: val for k, val in obj(run.get("counts")).items()},
            **{"raw_count_" + k: val for k, val in obj(raw.get("raw_output_list_counts")).items()},
            "raw_to_use_status": ar["overall_status"], "use_to_seg_status": br["overall_status"],
            "visual_report_path": v if v in names else None,
            **cols("visual_", visual, "status reason timeline_events events_with_usable_timestamps temporal_data_available timeline_expected figure_created expected_behavior"),
        })
    output.mkdir(parents=True, exist_ok=True)
    for filename, rows in files.items():
        fields = list(dict.fromkeys(key for row in rows for key in row))
        with (output / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    return len(metadatas)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--archive", type=Path)
    source.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--month", default="202611", help="UTC run month as YYYYMM")
    parser.add_argument("--output-dir", type=Path, default=Path("evaluation/results"))
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", args.month):
        parser.error("Use YYYYMM for --month")
    if args.archive:
        with ZipFile(args.archive) as archive:
            count = build(archive.namelist(), archive.read, args.month, args.output_dir)
    else:
        names = (p.relative_to(args.root).as_posix()
                 for p in (args.root / "evaluation" / "experiments").rglob("*.json"))
        count = build(names, lambda p: (args.root / p).read_bytes(), args.month, args.output_dir)
    print(f"Wrote three CSVs covering {count} runs to {args.output_dir}")


if __name__ == "__main__":
    main()
