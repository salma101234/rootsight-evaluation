from pathlib import Path
import pandas as pd
import json
from collections import defaultdict

from utils.config import get_dataset_path


def run_tracediag(
    output_path="outputs/raw/tracediag_output.json",
    case_dir=None
):

    case_path = Path(get_dataset_path() if case_dir is None else case_dir).resolve()
    traces = pd.read_csv(case_path / "traces.csv")

    print("Trace columns:")
    print(traces.columns.tolist())

    required_columns = [
        "traceID",
        "spanID",
        "serviceName",
        "duration",
        "statusCode",
        "parentSpanID"
    ]

    for col in required_columns:
        if col not in traces.columns:
            raise ValueError(
                f"Missing required column: {col}"
            )

    traces["duration"] = pd.to_numeric(
        traces["duration"],
        errors="coerce"
    ).fillna(0)

    traces["statusCode"] = pd.to_numeric(
        traces["statusCode"],
        errors="coerce"
    ).fillna(0)

    service_scores = defaultdict(float)
    service_span_count = defaultdict(int)
    service_error_count = defaultdict(int)

    max_duration = traces["duration"].max()

    if max_duration == 0:
        max_duration = 1

    for _, row in traces.iterrows():
        service = str(row["serviceName"])

        duration_score = (
            float(row["duration"])
            / max_duration
        )

        error_score = (
            1.0
            if int(row["statusCode"]) >= 400
            else 0.0
        )

        score = duration_score + error_score

        service_scores[service] += score
        service_span_count[service] += 1
        service_error_count[service] += int(
            error_score
        )

    ranked = []

    for service, score in service_scores.items():

        normalized_score = (
            score
            / max(
                service_span_count[service],
                1
            )
        )

        ranked.append({
            "service": service,
            "score": round(
                normalized_score,
                4
            ),
            "span_count": (
                service_span_count[service]
            ),
            "error_count": (
                service_error_count[service]
            )
        })

    ranked = sorted(
        ranked,
        key=lambda x: x["score"],
        reverse=True
    )

    for i, item in enumerate(
        ranked,
        start=1
    ):
        item["rank"] = i

    span_lookup = {}

    for _, row in traces.iterrows():

        span_lookup[
            str(row["spanID"])
        ] = {
            "service": str(
                row["serviceName"]
            ),
            "traceID": str(
                row["traceID"]
            ),
            "duration": float(
                row["duration"]
            ),
            "statusCode": int(
                row["statusCode"]
            ),
            "parentSpanID": str(
                row["parentSpanID"]
            )
        }

    causal_links = []

    for _, row in traces.iterrows():

        parent_id = str(
            row["parentSpanID"]
        )

        child_service = str(
            row["serviceName"]
        )

        if parent_id in span_lookup:

            parent_service = (
                span_lookup[
                    parent_id
                ]["service"]
            )

            if parent_service != child_service:

                causal_links.append({
                    "source": parent_service,
                    "target": child_service,
                    "type": (
                        "trace_parent_child"
                    ),
                    "traceID": str(
                        row["traceID"]
                    ),
                    "duration": float(
                        row["duration"]
                    ),
                    "statusCode": int(
                        row["statusCode"]
                    )
                })

    seen = set()
    deduped_links = []

    for link in causal_links:

        pair = (
            link["source"],
            link["target"]
        )

        if pair not in seen:

            deduped_links.append(
                link
            )

            seen.add(
                pair
            )

    suspicious_spans = []

    for _, row in (
        traces
        .sort_values(
            "duration",
            ascending=False
        )
        .head(10)
        .iterrows()
    ):

        suspicious_spans.append({
            "traceID": str(
                row["traceID"]
            ),
            "spanID": str(
                row["spanID"]
            ),
            "service": str(
                row["serviceName"]
            ),
            "operation": str(
                row.get(
                    "operationName",
                    ""
                )
            ),
            "duration": float(
                row["duration"]
            ),
            "statusCode": int(
                row["statusCode"]
            )
        })

    output = {
        "method": "TraceDiag-style",
        "scenario": f"{case_path.parent.name}/{case_path.name}",
        "ranking_basis": (
            "span duration and error status"
        ),
        "ranked_root_causes": ranked,
        "causal_links": deduped_links,
        "suspicious_spans": suspicious_spans
    }

    output_path = Path(
        output_path
    )

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with open(
        output_path,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            output,
            f,
            indent=2
        )

    print(
        "\nTop ranked services:"
    )

    for item in ranked[:10]:
        print(item)

    print(
        "\nSample causal links:"
    )

    for link in deduped_links[:10]:
        print(link)

    print(
        "\nSuspicious spans:"
    )

    for span in suspicious_spans[:5]:
        print(span)

    print(
        f"\nSaved output to: "
        f"{output_path}"
    )

    return output_path