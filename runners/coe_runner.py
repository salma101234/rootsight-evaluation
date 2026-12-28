"""
CoE Runner for RootSight

This module implements the CoE inspired experimental RCA
procedure used to generate representative diagnostic output
for the RootSight evaluation.

It is a simplified experimental implementation and is not
intended to reproduce the complete official CoE algorithm.
"""
from pathlib import Path
import pandas as pd
import json
from collections import Counter

from utils.config import get_dataset_path


def run_coe(
    output_path="outputs/raw/coe_output.json",
    case_dir=None
):

    case_path = Path(get_dataset_path() if case_dir is None else case_dir).resolve()
    traces = pd.read_csv(case_path / "traces.csv")

    span_lookup = {}

    for _, row in traces.iterrows():
        span_lookup[str(row["spanID"])] = {
            "service": str(row["serviceName"]),
            "time": row["time"],
            "operation": row.get("operationName", "")
        }

    edges = []

    for _, row in traces.iterrows():
        parent_id = str(row["parentSpanID"])
        child_service = str(row["serviceName"])

        if parent_id in span_lookup:
            parent_service = span_lookup[parent_id]["service"]

            if parent_service != child_service:
                edges.append({
                    "source": parent_service,
                    "target": child_service,
                    "source_time": str(
                        span_lookup[parent_id]["time"]
                    ),
                    "target_time": str(row["time"]),
                    "type": "trace_dependency"
                })

    seen = set()
    deduped_edges = []

    for edge in edges:
        pair = (
            edge["source"],
            edge["target"]
        )

        if pair not in seen:
            deduped_edges.append(edge)
            seen.add(pair)

    service_counter = Counter()

    for edge in deduped_edges:
        service_counter[edge["source"]] += 1
        service_counter[edge["target"]] += 1

    ranked_services = []

    total = sum(service_counter.values())

    for rank, (service, count) in enumerate(
        service_counter.most_common(),
        start=1
    ):
        ranked_services.append({
            "service": service,
            "rank": rank,
            "score": round(
                count / total,
                4
            ),
            "dependency_count": count
        })

    output = {
        "method": "Trace-based CoE-inspired",
        "scenario": f"{case_path.parent.name}/{case_path.name}",
        "ranked_root_causes": ranked_services,
        "causal_chain": deduped_edges
    }

    output_path = Path(output_path)

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with output_path.open(
        "w",
        encoding="utf-8"
    ) as f:
        json.dump(
            output,
            f,
            indent=2
        )

    print("Top ranked services:")

    for item in ranked_services[:10]:
        print(item)

    print("\nTrace-based causal chain:")

    for edge in deduped_edges[:20]:
        print(edge)

    print(
        f"\nSaved output to {output_path}"
    )

    return output_path
