from pathlib import Path
import pandas as pd
import json
from collections import Counter

from utils.config import get_dataset_path


def find_time_column(df):
    for col in df.columns:
        c = col.lower()
        if c in ["time", "timestamp", "starttime", "starttimemillis", "ts"]:
            return col
    for col in df.columns:
        c = col.lower()
        if "time" in c or "timestamp" in c:
            return col
    return df.columns[0]


def parse_time(series):
    numeric = pd.to_numeric(series, errors="coerce")

    if numeric.notna().sum() > 0:
        max_val = numeric.dropna().max()

        if max_val > 1e17:
            return pd.to_datetime(numeric, unit="ns", errors="coerce")
        elif max_val > 1e14:
            return pd.to_datetime(numeric, unit="us", errors="coerce")
        elif max_val > 1e11:
            return pd.to_datetime(numeric, unit="ms", errors="coerce")
        elif max_val > 1e9:
            return pd.to_datetime(numeric, unit="s", errors="coerce")

    return pd.to_datetime(series, errors="coerce")


def find_service_column_strict(df):
    exact_names = ["service", "serviceName", "service_name", "cmdb_id"]

    for name in exact_names:
        if name in df.columns:
            return name

    lower_map = {col.lower(): col for col in df.columns}
    for name in ["service", "servicename", "service_name", "cmdb_id"]:
        if name in lower_map:
            return lower_map[name]

    return None


def find_message_column(df):
    exact_names = ["message", "msg", "content", "log"]

    for name in exact_names:
        if name in df.columns:
            return name

    lower_map = {col.lower(): col for col in df.columns}
    for name in exact_names:
        if name in lower_map:
            return lower_map[name]

    return df.columns[-1]


def extract_service_from_metric_col(col_name):
    prefixes = [
        "adservice",
        "cartservice",
        "checkoutservice",
        "currencyservice",
        "emailservice",
        "frontend",
        "paymentservice",
        "productcatalogservice",
        "recommendationservice",
        "redis",
        "shippingservice",
    ]

    for prefix in prefixes:
        if col_name.startswith(prefix + "_"):
            return prefix

    return "unknown_service"


def build_coe_event():

    case_path = get_dataset_path()

    logs = pd.read_csv(case_path / "logs.csv")
    metrics = pd.read_csv(case_path / "metrics.csv")
    traces = pd.read_csv(case_path / "traces.csv")

    print("Files loaded")

    print("\nLOGS COLUMNS:")
    print(logs.columns.tolist())

    print("\nMETRICS COLUMNS:")
    print(metrics.columns.tolist())

    print("\nTRACES COLUMNS:")
    print(traces.columns.tolist())

    events = []

    # LOG EVENTS
    logs_time_col = find_time_column(logs)
    logs_service_col = find_service_column_strict(logs)
    logs_message_col = find_message_column(logs)

    logs_time = parse_time(logs[logs_time_col])

    for i, row in logs.head(200).iterrows():
        ts = logs_time.iloc[i]
        if pd.isna(ts):
            continue

        service = str(row[logs_service_col]) if logs_service_col else "unknown_service"
        label = str(row[logs_message_col])[:100]

        events.append({
            "timestamp": ts,
            "service": service,
            "type": "log",
            "label": label
        })

    # TRACE EVENTS
    traces_time_col = find_time_column(traces)
    traces_service_col = find_service_column_strict(traces)

    traces_time = parse_time(traces[traces_time_col])

    for i, row in traces.head(200).iterrows():
        ts = traces_time.iloc[i]
        if pd.isna(ts):
            continue

        service = str(row[traces_service_col]) if traces_service_col else "unknown_service"

        events.append({
            "timestamp": ts,
            "service": service,
            "type": "trace",
            "label": f"trace:{row.get('operationName', 'operation')}"
        })

    # METRIC EVENTS
    metrics_time_col = find_time_column(metrics)
    metrics_time = parse_time(metrics[metrics_time_col])

    metric_value_columns = [col for col in metrics.columns if col != metrics_time_col]

    for col in metric_value_columns[:10]:
        service_name = extract_service_from_metric_col(col)

        for i, value in metrics[col].head(5).items():
            ts = metrics_time.iloc[i]
            if pd.isna(ts):
                continue

            if pd.isna(value):
                continue

            events.append({
                "timestamp": ts,
                "service": service_name,
                "type": "metric",
                "label": f"metric:{col}"
            })

    # SORT EVENTS
    events = sorted(events, key=lambda x: x["timestamp"])

    print("\nTotal events:", len(events))
    print("\nSample events:")
    for e in events[:20]:
        print(e)

    # BUILD SIMPLE CAUSAL CHAIN
    causal_chain = []

    for i in range(len(events) - 1):
        current_event = events[i]
        next_event = events[i + 1]

        if current_event["service"] != next_event["service"]:
            causal_chain.append({
                "source": current_event["service"],
                "target": next_event["service"],
                "source_time": str(current_event["timestamp"]),
                "target_time": str(next_event["timestamp"])
            })

    # REMOVE DUPLICATE PAIRS
    deduped_chain = []
    seen_pairs = set()

    for edge in causal_chain:
        pair = (edge["source"], edge["target"])
        if pair not in seen_pairs:
            deduped_chain.append(edge)
            seen_pairs.add(pair)

    causal_chain = deduped_chain

    # REMOVE LOW QUALITY SERVICES BEFORE RANKING
    filtered_events = [
        event for event in events
        if event["service"] not in ["unknown_service", "metric_source"]
    ]

    # RANK SERVICES
    service_counter = Counter(event["service"] for event in filtered_events)

    ranked_root_causes = []
    for rank, (service, count) in enumerate(service_counter.most_common(), start=1):
        ranked_root_causes.append({
            "service": service,
            "rank": rank,
            "score": round(count / len(filtered_events), 4),
            "event_count": count
        })

    # BUILD FINAL COE STYLE OUTPUT
    coe_output = {
        "method": "CoE-style",
        "scenario": "checkoutservice_cpu/1",
        "total_events": len(events),
        "filtered_events_for_ranking": len(filtered_events),
        "ranked_root_causes": ranked_root_causes,
        "causal_chain": causal_chain,
        "events": [
            {
                "timestamp": str(event["timestamp"]),
                "service": event["service"],
                "type": event["type"],
                "label": event["label"]
            }
            for event in events
        ]
    }

    # SAVE JSON
    output_path = Path("outputs/raw/coe_output.json")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(coe_output, f, indent=2)

    print("\nTop ranked services:")
    for item in ranked_root_causes[:10]:
        print(item)

    print("\nSample causal chain:")
    for edge in causal_chain[:10]:
        print(edge)

    print(f"\nSaved output to: {output_path}")

    return output_path