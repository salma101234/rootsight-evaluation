import json
from pathlib import Path
from datetime import datetime, timezone


SERVICE_RANKING_SCORE = {
    "label": "Service ranking score",
    "type": "heuristic",
    "definition": (
        "Mean across a service's spans of span duration divided by the "
        "maximum span duration in the case, plus 1 for each span whose "
        "integer status code is at least 400 before averaging. A zero "
        "maximum duration is replaced by 1."
    ),
    "rounding_decimal_places": 4,
    "ranking_order": "descending",
}


def svc_id(service):
    return "svc_" + service.replace("-", "_").replace(" ", "_")


def generate_tracediag_use(input_path, output_path):

    input_path = Path(input_path)
    output_path = Path(output_path)

    # --------------------------------------------------
    # LOAD RAW TRACEDIAG OUTPUT
    # --------------------------------------------------

    with open(input_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    ranked = data["ranked_root_causes"]
    links = data["causal_links"]
    spans = data["suspicious_spans"]
    scenario_name = data.get("scenario", "unknown")

    ranking_basis = data.get("ranking_basis")
    score_semantics = {}
    if (
        data.get("method") == "TraceDiag-style"
        and ranking_basis == "span duration and error status"
    ):
        score_semantics["service_ranking_score"] = SERVICE_RANKING_SCORE

    # --------------------------------------------------
    # ENTITIES
    # --------------------------------------------------

    entities = [
        {
            "id": svc_id(item["service"]),
            "name": item["service"],
            "type": "service",
            "confidence": None if score_semantics else item["score"]
        }
        for item in ranked
    ]

    # --------------------------------------------------
    # ROOT CAUSES
    # --------------------------------------------------

    root_causes = [
        {
            "entity_id": svc_id(item["service"]),
            "rank": item["rank"],
            "score": item["score"],
            "diagnostic_metadata": {
                **{
                    key: value for key, value in item.items()
                    if key not in {"service", "rank", "score"}
                },
                **(
                    {"score_semantics_ref": "service_ranking_score"}
                    if score_semantics else {}
                ),
            }
        }
        for item in ranked
    ]

    # --------------------------------------------------
    # RELATIONSHIPS, EVIDENCE AND EVENTS
    # --------------------------------------------------

    relationships = []
    evidence = []
    events = []

    # --------------------------------------------------
    # CAUSAL LINKS
    # --------------------------------------------------

    for i, link in enumerate(links, start=1):

        ev_id = f"ev_{i:03d}"
        evt_id = f"evt_{i:03d}"

        relationships.append({
            "source": svc_id(link["source"]),
            "target": svc_id(link["target"]),
            "type": link.get("type", "trace_parent_child"),
            "weight": None,
            "evidence_ids": [ev_id]
        })

        evidence.append({
            "id": ev_id,
            "type": "trace",
            "entity_id": svc_id(link["source"]),
            "timestamp": None,
            "title": "Trace parent-child dependency",
            "details": dict(link),
            "content": (
                f"{link['source']} calls "
                f"{link['target']} in trace "
                f"{link['traceID']} with duration "
                f"{link['duration']} and status "
                f"{link['statusCode']}."
            )
        })

        events.append({
            "id": evt_id,
            "entity_id": svc_id(link["source"]),
            "timestamp": None,
            "severity": None,
            "label": (
                f"{link['source']} → "
                f"{link['target']}"
            ),
            "evidence_ids": [ev_id]
        })

    # --------------------------------------------------
    # SUSPICIOUS SPANS
    # --------------------------------------------------

    start_index = len(evidence) + 1

    # Preserve every suspicious span supplied by the RCA runner.
    # The interface can limit how many it displays, if needed.
    for j, span in enumerate(
        spans,
        start=start_index
    ):

        ev_id = f"ev_{j:03d}"
        evt_id = f"evt_{j:03d}"

        evidence.append({
            "id": ev_id,
            "type": "trace_span",
            "entity_id": svc_id(span["service"]),
            "timestamp": None,
            "title": "Suspicious high-duration span",
            "details": dict(span),
            "content": (
                f"Service {span['service']} "
                f"has suspicious span "
                f"{span['spanID']} in trace "
                f"{span['traceID']} with duration "
                f"{span['duration']}."
            )
        })

        events.append({
            "id": evt_id,
            "entity_id": svc_id(span["service"]),
            "timestamp": None,
            "severity": None,
            "label": (
                f"High-duration span in "
                f"{span['service']}"
            ),
            "evidence_ids": [ev_id]
        })

    # --------------------------------------------------
    # FINAL USE
    # --------------------------------------------------

    rootsight_json = {

        "metadata": {
            "schema_version": "1.0",
            "source_method": data.get("method", "TraceDiag-style"),
            "ranking_basis": ranking_basis,
            **({"score_semantics": score_semantics} if score_semantics else {}),
            "generated_at": (
                datetime.now(timezone.utc)
                .isoformat()
                .replace("+00:00", "Z")
            ),
            "scenario_name": scenario_name,
            "provenance": {
                "dataset": "RCAEval RE2-OB",
                "scenario_id": scenario_name,
                "notes": (
                    "Converted from TraceDiag-style "
                    "trace duration and dependency output"
                )
            }
        },

        "incident": {
            "incident_id": (
                scenario_name.replace("/", "_").replace("\\", "_") + "_tracediag"
            ),
            "system": "Online Boutique",
            "title": f"TraceDiag-style analysis of {scenario_name}",
            "summary": (
                "Root cause ranking is derived from "
                "trace duration and service span behaviour, "
                "with trace parent-child relationships "
                "used as explanation evidence."
            ),
            "start_time": None,
            "end_time": None
        },

        "entities": entities,
        "root_causes": root_causes,
        "relationships": relationships,
        "events": events,
        "evidence": evidence
    }

    # --------------------------------------------------
    # SAVE
    # --------------------------------------------------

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
            rootsight_json,
            f,
            indent=2
        )

    print(
        f"Saved RootSight JSON to: "
        f"{output_path}"
    )

    return output_path
