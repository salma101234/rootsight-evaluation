import json
from pathlib import Path
from datetime import datetime, timezone


def svc_id(service):
    """Create the canonical RootSight service identifier."""
    return "svc_" + service.replace("-", "_").replace(" ", "_")


def unix_to_iso(timestamp):
    """Convert Unix timestamp to ISO 8601 UTC format."""
    return (
        datetime.fromtimestamp(timestamp, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def generate_slim_use(
    input_path,
    output_path,
    system="Online Boutique",
    dataset="RCAEval RE2-OB"
):
    """
    Convert SLIM-inspired raw RCA output into RootSight USE format.

    The adapter preserves:
    - ranked root-cause candidates
    - ranking scores
    - score semantics
    - triggered metric rules
    - rule confidence
    - metric observations
    - timestamps

    No service relationships are created because the SLIM-inspired
    raw output does not provide causal or dependency relationships.
    """

    input_path = Path(input_path)

    with input_path.open("r", encoding="utf-8") as f:
        slim_data = json.load(f)

    ranked = slim_data.get("ranked_root_causes", [])
    rules = slim_data.get("triggered_rules", [])

    scenario_name = slim_data.get("scenario", "unknown")

    incident_id = (
        scenario_name
        .replace("/", "_")
        .replace("\\", "_")
        + "_slim"
    )

    # --------------------------------------------------
    # ENTITIES
    # --------------------------------------------------

    entities = []

    for item in ranked:
        entities.append({
            "id": svc_id(item["service"]),
            "name": item["service"],
            "type": "service",
            "confidence": item["score"]
        })

    # --------------------------------------------------
    # ROOT CAUSES
    # --------------------------------------------------

    root_causes = []

    root_causes = []

    for item in ranked:
        root_causes.append({
            "entity_id": svc_id(item["service"]),
            "rank": item["rank"],
            "score": item["score"],

            "diagnostic_metadata": {
                "eligible_metric_count": item.get("eligible_metric_count"),
                "rule_hit_count": item.get("rule_hit_count"),
                "rule_hit_rate": item.get("rule_hit_rate"),
                "mean_rule_confidence": item.get("mean_rule_confidence"),
                "raw_localisation_score": item.get(
                    "raw_localisation_score"
                ),
                "score_metadata": item.get(
                    "score_metadata",
                    {}
                )
            }
        })

    # --------------------------------------------------
    # RELATIONSHIPS
    # --------------------------------------------------
    #
    # SLIM-inspired output does not provide causal or
    # dependency relationships. Do not infer them.
    #

    relationships = []

    # --------------------------------------------------
    # EVIDENCE AND EVENTS
    # --------------------------------------------------

    evidence = []
    events = []

    for i, rule in enumerate(rules, start=1):

        evidence_id = f"ev_{i:03d}"
        event_id = f"evt_{i:03d}"

        service = rule["service"]
        entity_id = svc_id(service)

        timestamp = unix_to_iso(rule["timestamp"])

        # Preserve the original SLIM-inspired rule information.
        evidence.append({
            "id": evidence_id,
            "type": "metric",
            "entity_id": entity_id,
            "timestamp": timestamp,
            "title": "SLIM-inspired metric rule",
            "content": rule["interpretation"],

            "details": {
                "rule_id": rule["rule_id"],
                "metric": rule["metric"],
                "source_column": rule["source_column"],
                "condition": rule["condition"],
                "direction": rule["direction"],
                "observed_value": rule["observed_value"],
                "baseline_median": rule["baseline_median"],
                "deviation_score": rule["deviation_score"],
                "rule_confidence": rule["rule_confidence"],
                "deviation_method": rule["deviation_method"],
                "metric_value_type": rule["metric_value_type"],
                "rule_source": rule["rule_source"]
            }
        })

        # A rule already contains an observed timestamp, so it can
        # be represented as a genuine metric anomaly event.
        events.append({
            "id": event_id,
            "entity_id": entity_id,
            "timestamp": timestamp,
            "severity": rule["rule_confidence"],
            "label": rule["interpretation"],
            "evidence_ids": [evidence_id]
        })

    # --------------------------------------------------
    # INCIDENT TIME RANGE
    # --------------------------------------------------

    if rules:
        timestamps = [
            unix_to_iso(rule["timestamp"])
            for rule in rules
        ]

        start_time = min(timestamps)
        end_time = max(timestamps)

    else:
        start_time = None
        end_time = None

    # --------------------------------------------------
    # METADATA
    # --------------------------------------------------

    generated_at = (
        datetime.now(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )

    use_data = {
        "metadata": {
            "schema_version": "1.0",

            "source_method": slim_data.get(
                "method",
                "SLIM-inspired"
            ),

            "implementation_type": slim_data.get(
                "implementation_type",
                "inspired"
            ),

            "generated_at": generated_at,
            "scenario_name": scenario_name,

            "input_modality": slim_data.get(
                "input_modality",
                "metrics"
            ),

            "ranking_basis": slim_data.get(
                "ranking_basis"
            ),

            "score_semantics": slim_data.get(
                "score_semantics",
                {}
            ),

            "candidate_scope": slim_data.get(
                "candidate_scope"
            ),

            "candidate_identification": slim_data.get(
                "candidate_identification"
            ),

            "rule_generation": slim_data.get(
                "rule_generation",
                {}
            ),

            "provenance": {
                "dataset": dataset,
                "scenario_id": scenario_name,
                "notes": (
                    "Converted from SLIM-inspired "
                    "metric-based RCA output"
                )
            }
        },

        "incident": {
            "incident_id": incident_id,
            "system": system,
            "title": (
                f"RCAEval scenario {scenario_name}"
            ),
            "summary": (
                "SLIM-inspired metric-based diagnostic output "
                "converted into RootSight canonical USE format."
            ),
            "start_time": start_time,
            "end_time": end_time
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
            use_data,
            f,
            indent=2
        )

    return output_path