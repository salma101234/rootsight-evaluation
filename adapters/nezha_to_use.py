"""Map one run_nezha_export.py case into the supplied USE v1.0 schema.

Standard library only. Compatible with Python 3.6 and newer.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path


def _nonempty(value, path):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(path + " must be a nonempty string")
    return value


def _integer(value, path, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(path + " must be an integer >= " + str(minimum))


def _id(prefix, value):
    return prefix + hashlib.sha256(value.encode("utf-8")).hexdigest()


def build_nezha_use(data, scenario_name=None, dataset=None):
    """Return USE for exactly one exported case, without changing its input.

    USE rank is the native list POSITION, not Nezha's tie-aware benchmark rank.
    Candidates are diagnostic patterns, not aggregated service predictions.
    """
    if not isinstance(data, dict) or data.get("export_schema_version") not in ("1.0", "1.1"):
        raise ValueError("Expected one Nezha export case with export_schema_version 1.0")
    method = _nonempty(data.get("method"), "method")
    namespace = _nonempty(data.get("namespace"), "namespace")
    _integer(data.get("case_index"), "case_index", 1)
    context = data.get("context")
    if not isinstance(context, dict):
        raise ValueError("context must be an object")
    window = _nonempty(context.get("abnormal_window_time"), "context.abnormal_window_time")
    patterns = data.get("patterns")
    if not isinstance(patterns, list):
        raise ValueError("patterns must be an explicit list")
    # Reject non-JSON/nonfinite data rather than silently changing its values.
    json.dumps(data, allow_nan=False)
    if scenario_name is None:
        scenario_name = "nezha/{}/case_{:04d}/{}".format(namespace, data["case_index"], window)
    _nonempty(scenario_name, "scenario_name")
    if dataset is None:
        dataset = "Nezha supplied benchmark (namespace={})".format(namespace)
    _nonempty(dataset, "dataset")
    case_identity = json.dumps([namespace, data["case_index"], window], ensure_ascii=False)
    analysis_id = _id("analysis_", case_identity)
    entities = [{"id": analysis_id, "name": scenario_name,
                 "type": "analysis_context", "confidence": None}]
    roots, relationships, evidence = [], [], []
    native_context = {key: deepcopy(value) for key, value in data.items() if key != "patterns"}
    evidence.append({
        "id": "ev_case_context", "type": "rca_context", "entity_id": analysis_id,
        "timestamp": None, "title": "Native Nezha export context",
        "content": "Case context and export metadata. The query window is not an observed event timestamp.",
        "details": {"native_export_context": native_context},
    })
    pods = {}
    seen_positions = set()
    for index, item in enumerate(patterns, 1):
        if not isinstance(item, dict):
            raise ValueError("Every pattern must be an object")
        position = item.get("position")
        _integer(position, "pattern.position", 1)
        if position != index or position in seen_positions:
            raise ValueError("Pattern positions must be unique, contiguous, and in native list order")
        seen_positions.add(position)
        native = item.get("native")
        descriptions = item.get("event_descriptions")
        if not isinstance(native, dict) or not isinstance(descriptions, dict):
            raise ValueError("Pattern native and event_descriptions must be objects")
        pod = _nonempty(native.get("pod"), "native.pod")
        event_pair = _nonempty(native.get("events"), "native.events")
        parts = event_pair.split("_")
        if len(parts) != 2 or not all(x.isdigit() for x in parts):
            raise ValueError("native.events must contain two numeric template identifiers")
        score = native.get("score")
        if isinstance(score, bool) or not isinstance(score, (float, int)) or not math.isfinite(score):
            raise ValueError("native.score must be a finite number")
        _integer(native.get("deepth"), "native.deepth")
        for name, expected in zip(("source_template_id", "target_template_id"), map(int, parts)):
            actual = descriptions.get(name)
            _integer(actual, "event_descriptions." + name)
            if actual != expected:
                raise ValueError("Template description identifier contradicts native.events")
        for name in ("source", "target"):
            if not isinstance(descriptions.get(name), str):
                raise ValueError("event_descriptions." + name + " must be a string")
        if pod not in pods:
            pods[pod] = _id("pod_", pod)
            entities.append({"id": pods[pod], "name": pod,
                             "type": "service_instance", "confidence": None})
        pattern_id = "pattern_{:04d}".format(position)
        evidence_id = "ev_pattern_{:04d}".format(position)
        entities.append({"id": pattern_id,
                         "name": "{} | pattern {} | position {}".format(pod, event_pair, position),
                         "type": "diagnostic_pattern", "confidence": None})
        roots.append({
            "entity_id": pattern_id, "rank": position, "score": score,
            "diagnostic_metadata": {
                "native_pattern": deepcopy(native), "native_position": position,
                "rank_semantics": "native_pattern_list_position",
                "event_descriptions": deepcopy(descriptions),
            },
        })
        evidence.append({
            "id": evidence_id, "type": "diagnostic_pattern", "entity_id": pattern_id,
            "timestamp": None, "title": "Nezha ranked event pattern",
            "content": "Source template: {}\nTarget template: {}".format(descriptions["source"], descriptions["target"]),
            "details": {"native_export_pattern": deepcopy(item)},
        })
        relationships.append({
            "source": pattern_id, "target": pods[pod], "type": "associated_with",
            "weight": None, "evidence_ids": [evidence_id],
        })
    return {
        "metadata": {
            "schema_version": "1.0", "source_method": method,
            "implementation_type": "original_with_export_launcher",
            "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "scenario_name": scenario_name, "input_modality": ["logs", "metrics", "traces"],
            "candidate_scope": "Native ranked event patterns associated with full pod identifiers",
            "candidate_identification": "One diagnostic_pattern entity per exported native pattern; no service aggregation",
            "ranking_basis": "Native result list order: descending pattern score, then descending deepth",
            "score_semantics": {
                "score_type": "native_nezha_pattern_score",
                "meaning": "Pattern frequency comparison score preserved without calibration or normalisation",
                "display_normalisation": "none", "cross_method_comparable": False,
                "rank_semantics": "USE rank is one based native list position; not a tie aware service or benchmark rank",
            },
            "provenance": {
                "dataset": dataset, "scenario_id": scenario_name,
                "notes": "Native export context is in ev_case_context. Pattern records are retained in evidence details. associated_with links encode native pod association, not service causality. No observed timestamps, severity, or confidence are inferred. Export does not repair original Nezha ranking errors; retain its manifest and log.",
            },
        },
        "incident": {
            "incident_id": _id("nezha_", case_identity),
            "system": {"hipster": "Online Boutique", "ts": "TrainTicket"}.get(namespace, namespace),
            "title": "Nezha analysis of " + scenario_name,
            "summary": "{} native diagnostic patterns associated with {} service instances. Event timing is unavailable.".format(len(patterns), len(pods)),
            "start_time": None, "end_time": None,
        },
        "entities": entities, "root_causes": roots, "relationships": relationships,
        "events": [], "evidence": evidence,
    }


def generate_nezha_use(input_path, output_path, scenario_name=None, dataset=None):
    """File interface matching generate_tracediag_use; returns output Path."""
    input_path, output_path = Path(input_path), Path(output_path)
    if input_path.resolve() == output_path.resolve():
        raise ValueError("Input and output paths must differ")
    with input_path.open(encoding="utf-8") as stream:
        data = json.load(stream)
    use = build_nezha_use(data, scenario_name=scenario_name, dataset=dataset)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as stream:
        json.dump(use, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    print("Saved RootSight JSON to: " + str(output_path))
    return output_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_path", help="One exported case JSON, not manifest.json")
    parser.add_argument("output_path", help="Destination USE JSON")
    parser.add_argument("--scenario-name")
    parser.add_argument("--dataset", help="Actual source dataset label")
    args = parser.parse_args()
    generate_nezha_use(args.input_path, args.output_path, args.scenario_name, args.dataset)


if __name__ == "__main__":
    main()
