"""Benchmark direct USE and SEG view generation on a saved pilot.

Save this file as evaluation/benchmark_eq3.py next to the model aware
compare_eq3.py. Run from the RootSight project root:

    python -m evaluation.benchmark_eq3 --model nezha

Other model names are coe, tracediag, slim, and causelens. The saved pilot
paths come from compare_eq3.py. For custom inputs, use --use and --seg.
The default converter is transformations/use_to_seg.py; use --converter
to select another. Reports are written to evaluation/eq3-results by
default; use --output-dir to change that location.

Each total workload starts from loaded USE, prepares once, and directly
times 1, 10, or 100 view requests. SEG preparation builds one graph.
"""

import argparse
import json
import platform
import runpy
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter_ns


def prepare(model, *, graph):
    nodes = model["nodes" if graph else "entities"]
    edges = model["edges" if graph else "relationships"]
    findings = {} if graph else {r["entity_id"]: r for r in model["root_causes"]}
    names = {n["id"]: n["label" if graph else "name"] for n in nodes}
    evidence = {
        e["evidence_id" if graph else "id"]: e["details"]
        for e in model["evidence_links" if graph else "evidence"]
    }
    rows = model["attributes"]["relationships"] if graph else None
    return nodes, edges, findings, names, evidence, rows


def view_data(prepared):
    nodes, edges, findings, names, evidence, rows = prepared
    graph = rows is not None
    node_data = []
    for node in nodes:
        node_id = node["id"]
        ranking = node if graph else findings.get(node_id, {})
        node_data.append((node_id, names[node_id], ranking.get("rank"), ranking.get("score")))
    if graph:
        relationship_data = [
            (r["source_id"], r["source_name"], r["target_id"], r["target_name"],
             r["type"], r["weight"], tuple(r["evidence_ids"]))
            for r in rows
        ]
    else:
        relationship_data = [
            (r["source"], names[r["source"]], r["target"], names[r["target"]],
             r["type"], r.get("weight", 0.0), tuple(r["evidence_ids"]))
            for r in edges
        ]
    graph_edges = [
        (r["source"], r["target"], r["relationship_type" if graph else "type"],
         r.get("weight"), tuple((ref, evidence[ref]) for ref in r["evidence_ids"]))
        for r in edges
    ]
    return node_data, graph_edges, relationship_data


def timing_samples(left, right, repetitions, iterations):
    """Alternate execution order and return nanoseconds per invocation for each sample."""
    samples = [[], []]
    calls = (left, right)
    for index in range(repetitions):
        order = (0, 1) if index % 2 == 0 else (1, 0)
        for slot in order:
            operation = calls[slot]
            start = perf_counter_ns()
            for _ in range(iterations):
                operation()
            samples[slot].append((perf_counter_ns() - start) / iterations)
    return samples


def compare_times(left, right, repetitions, iterations):
    return [median(times) for times in timing_samples(left, right, repetitions, iterations)]


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--model", type=str.lower, choices=("coe", "tracediag", "slim", "nezha", "causelens"))
    parser.add_argument("--output-dir", type=Path, default=Path("evaluation/eq3-results"))
    parser.add_argument("--use", type=Path)
    parser.add_argument("--seg", type=Path)
    parser.add_argument("--converter", type=Path, default=Path("transformations/use_to_seg.py"))
    args = parser.parse_args()

    if args.model:
        if args.use is not None or args.seg is not None:
            parser.error("Use either --model or both --use and --seg.")
        from evaluation.compare_eq3 import PILOTS

        relative_folder, _ = PILOTS[args.model]
        folder = Path("evaluation/experiments") / relative_folder
        args.use = folder / "use.json"
        args.seg = folder / "seg.json"
    elif args.use is None or args.seg is None:
        parser.error("Supply --model or both --use and --seg.")

    use = json.loads(args.use.read_text(encoding="utf-8"))
    saved_seg = json.loads(args.seg.read_text(encoding="utf-8"))
    build_seg = runpy.run_path(str(args.converter))["build_seg"]

    def prepare_use():
        return prepare(use, graph=False)

    def prepare_seg():
        return prepare(build_seg(use), graph=True)

    direct = prepare_use()
    graph = prepare_seg()
    expected = view_data(prepare(saved_seg, graph=True))
    if view_data(direct) != expected or view_data(graph) != expected:
        raise ValueError("Direct USE, regenerated SEG and archived SEG must produce equal view data.")

    def query_use():
        return view_data(direct)

    def query_seg():
        return view_data(graph)

    for _ in range(50):
        query_use()
        query_seg()
    prep = compare_times(prepare_use, prepare_seg, repetitions=31, iterations=10)
    query = compare_times(query_use, query_seg, repetitions=41, iterations=250)
    def workload(prepare_model, requests):
        prepared = prepare_model()
        for _ in range(requests):
            view_data(prepared)

    trial_count = 41
    totals = {}
    for requests in (1, 10, 100):
        samples = timing_samples(
            lambda: workload(prepare_use, requests),
            lambda: workload(prepare_seg, requests),
            repetitions=trial_count,
            iterations=1,
        )
        samples_ms = [[value / 1e6 for value in times] for times in samples]
        totals[requests] = {
            "median": [median(times) for times in samples_ms],
            "iqr": [
                q3 - q1
                for q1, _, q3 in (quantiles(times, method="inclusive") for times in samples_ms)
            ],
            "trials": samples_ms,
        }

    report = {
        "method": use["metadata"].get("source_method"),
        "scenario": use["metadata"].get("scenario_name"),
        "nodes": len(expected[0]),
        "relationships": len(expected[1]),
        "equivalent_outputs": True,
        "preparation_ms": [v / 1e6 for v in prep],
        "downstream_us": [v / 1e3 for v in query],
        "downstream_reduction_percent": 100 * (query[0] - query[1]) / query[0],
        "measured_total_ms": totals,
        "total_trials_per_workload": trial_count,
        "total_timing_scope": (
            "From loaded USE through one preparation and all view requests. "
            "SEG preparation includes one USE to SEG conversion. "
            "File loading and rendering are outside the timed workload."
        ),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "columns": ["direct_use", "seg"],
        "inputs": {
            "model": args.model,
            "use": args.use.as_posix(),
            "seg": args.seg.as_posix(),
            "converter": args.converter.as_posix(),
        },
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%fZ")
    path = args.output_dir / f"{args.model or 'custom'}-benchmark-measured-{stamp}.json"
    payload = json.dumps(report, indent=2)
    path.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    print(f"Saved: {path}", file=sys.stderr)


if __name__ == "__main__":
    main()
