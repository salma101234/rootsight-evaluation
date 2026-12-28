import json
from pathlib import Path
from datetime import datetime, timezone


DEPENDENCY_ENDPOINT_SCORE = {
    "label": "Normalised dependency endpoint score",
    "type": "heuristic",
    "definition": (
        "The service's endpoint count across deduplicated service dependencies "
        "divided by the total endpoint count across those dependencies."
    ),
    "cross_method_comparable": False,
}

def svc_id(service):
    """Create the canonical RootSight service identifier."""
    return "svc_" + service.replace("-", "_").replace(" ", "_")


def generate_coe_use(input_path, output_path, 
    scenario_name=None,
    incident_id=None,
    system="Online Boutique",
    title=None,
    dataset="RCAEval RE2-OB",
    start_time=None,
    end_time=None,
):
    """
    Convert trace based CoE output into the RootSight canonical USE form.

    This function contains the transformation logic that was previously
    implemented directly in convert_trace_to_rootsight_json.py.

    Parameters
    ----------
    input_path : str or pathlib.Path
        JSON file containing ranked_root_causes and causal_chain.

    output_path : str or pathlib.Path, optional
        Destination JSON file. If omitted, the result is only returned.

    Returns
    -------
    dict
        Canonical CoE / RootSight representation.
    """

    input_path = Path(input_path)

    with input_path.open("r", encoding="utf-8") as f:
        trace_data = json.load(f)

    ranked = trace_data["ranked_root_causes"]
    score_semantics = {}
    if (
        trace_data.get("method") == "Trace-based CoE-inspired"
        and trace_data.get("ranking_basis") is None
    ):
        score_semantics["normalised_dependency_endpoint_score"] = DEPENDENCY_ENDPOINT_SCORE

    edges = trace_data["causal_chain"]
    scenario_name = trace_data.get("scenario", scenario_name or "unknown")
    if incident_id is None:
        incident_id = scenario_name.replace("/", "_").replace("\\", "_") + "_coe"
    if title is None:
        title = f"CoE-style analysis of {scenario_name}"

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

    for item in ranked:
        root_cause = {
            "entity_id": svc_id(item["service"]),
            "rank": item["rank"],
            "score": item["score"]
        }

        # Preserve every native candidate field that has no dedicated USE field.
        diagnostic_metadata = {
            key: value for key, value in item.items()
            if key not in {"service", "rank", "score"}
        }
        if score_semantics:
            diagnostic_metadata["score_semantics_ref"] = "normalised_dependency_endpoint_score"
        if diagnostic_metadata:
            root_cause["diagnostic_metadata"] = diagnostic_metadata

        root_causes.append(root_cause)

    # --------------------------------------------------
    # RELATIONSHIPS, EVIDENCE AND EVENTS
    # --------------------------------------------------

    relationships = []
    evidence = []
    events = []

    for i, edge in enumerate(edges, start=1):

        ev_id = f"ev_{i:03d}"
        evt_id = f"evt_{i:03d}"

        source_id = svc_id(edge["source"])
        target_id = svc_id(edge["target"])

        relationships.append({
            "source": source_id,
            "target": target_id,
            "type": edge.get("type", "trace_dependency"),
            # No native relationship strength is supplied by this raw output.
            "weight": edge.get("weight"),
            "evidence_ids": [ev_id]
        })

        # Preserve the complete native relationship record as evidence details.
        # This retains source_time, target_time and any future native fields
        # without adding method-specific schema fields.
        evidence.append({
            "id": ev_id,
            "type": "trace",
            "entity_id": source_id,
            "timestamp": None,
            "title": "Trace dependency evidence",
            "details": dict(edge),
            "content": (
                f"{edge['source']} calls or depends on "
                f"{edge['target']}"
            )
        })

        events.append({
            "id": evt_id,
            "entity_id": source_id,
            "timestamp": None,
            "severity": edge.get("severity"),
            "label": f"{edge['source']} → {edge['target']}",
            "evidence_ids": [ev_id]
        })

    # --------------------------------------------------
    # METADATA AND INCIDENT
    # --------------------------------------------------

    generated_at = (
        datetime.now(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )

    use_data = {
        "metadata": {
            "schema_version": "1.0",
            "source_method": trace_data.get(
                "method",
                "Trace-based CoE-style"
            ),
            **({"score_semantics": score_semantics} if score_semantics else {}),
            "generated_at": generated_at,
            "scenario_name": scenario_name,
            "provenance": {
                "dataset": dataset,
                "scenario_id": scenario_name,
                "notes": (
                    "Converted from trace-based "
                    "CoE-style output"
                )
            }
        },

        "incident": {
            "incident_id": incident_id,
            "system": system,
            "title": title,
            "summary": (
                "Trace-based dependency output generated "
                "from RCAEval RE2-OB and converted into "
                "RootSight canonical JSON."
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
    # OPTIONAL SAVE
    # --------------------------------------------------

    if output_path is not None:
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


