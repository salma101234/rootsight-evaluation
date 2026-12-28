"""Shared Raw -> USE validation driven by the declared mapping contract.

The contract selects the profile for the source output structure. Both
profiles use the same audit policy and preserve native diagnostic values.
"""
from datetime import datetime, timezone
import math
import re
from .contracts import CONTRACTS, RAW_MAPPING_PROFILES
from .common import Audit, MISSING, USE_ALLOWED, extras, file_sizes, rows, shape, unique, use_structure, value

GENERATED_METADATA = {"schema_version", "generated_at", "provenance"}

# Reviewed definitions for raw export profiles whose scoring rule is known.
SCORE_SEMANTICS_PROFILES = {
    ("tracediag", "TraceDiag-style", "span duration and error status"): (
        "service_ranking_score",
        {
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
        },
        False,
    ),
    ("coe", "Trace-based CoE-inspired", None): (
        "normalised_dependency_endpoint_score",
        {
            "label": "Normalised dependency endpoint score",
            "type": "heuristic",
            "definition": (
                "The service's endpoint count across deduplicated service dependencies "
                "divided by the total endpoint count across those dependencies."
            ),
            "cross_method_comparable": False,
        },
        True,
    ),
}


def normal_time(v):
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return MISSING
    try:
        return datetime.fromtimestamp(v, timezone.utc).isoformat().replace("+00:00", "Z")
    except (OverflowError, ValueError, OSError):
        return MISSING


def comparisons(audit, area, source, projected, path):
    for key, expected in source.items():
        audit.check(area, path + "." + key, expected, value(projected, key))


def expected_optional(record, key):
    """Return a native value when supplied, otherwise None (unavailable)."""
    return record[key] if key in record else None


def _validate_service_ranking(method, raw, use, raw_path, use_path, runtime):
    audit = Audit()
    contract = CONTRACTS[method]
    spec = contract["records"]

    # A method may explicitly name its relationship collection. If it does not,
    # a conventional top-level `relationships` list is recognised generically.
    link_key = spec.get("links")
    if not link_key and isinstance(raw, dict) and isinstance(raw.get("relationships"), list):
        link_key = "relationships"

    list_keys = ["ranked_root_causes"]
    for key in (link_key, spec.get("spans"), spec.get("rules")):
        if key and key not in list_keys:
            list_keys.append(key)

    required = {"ranked_root_causes": ("service", "rank", "score")}
    if link_key:
        required[link_key] = ("source", "target", "type")
    if spec.get("spans"):
        required[spec["spans"]] = ("traceID", "spanID", "service", "duration")
    if spec.get("rules"):
        required[spec["rules"]] = ("rule_id", "service", "timestamp", "rule_confidence", "interpretation")

    raw = shape(audit, raw, "Raw", list_keys, (), required)
    for key in ("method", "scenario"):
        audit.require("structure", "Raw." + key,
                      isinstance(raw.get(key), str) and bool(raw.get(key)),
                      "required nonempty string")

    use = use_structure(audit, use)
    entities, roots = rows(use, "entities"), rows(use, "root_causes")
    evidence, events, relationships = rows(use, "evidence"), rows(use, "events"), rows(use, "relationships")
    ranked = rows(raw, "ranked_root_causes")
    metadata = use.get("metadata", {}) if isinstance(use.get("metadata"), dict) else {}
    source_method = raw.get("method")
    ranking_basis = raw.get("ranking_basis")
    score_profile = None
    if isinstance(source_method, str) and (ranking_basis is None or isinstance(ranking_basis, str)):
        score_profile = SCORE_SEMANTICS_PROFILES.get((method, source_method, ranking_basis))

    if score_profile is not None:
        semantics_ref, definition, copy_score_to_confidence = score_profile
        audit.check("derived_representation", "USE.metadata.score_semantics",
                    {semantics_ref: definition}, value(metadata, "score_semantics"))


    unique(audit, "structure", ranked, ("service",), "Raw.candidates")
    unique(audit, "structure", entities, ("name",), "USE.entity_names")
    by_name = {row.get("name"): row for row in entities if isinstance(row.get("name"), str)}
    by_id = {row.get("id"): row for row in entities if isinstance(row.get("id"), str)}
    root_by_id = {row.get("entity_id"): row for row in roots if isinstance(row.get("entity_id"), str)}

    source_services = [row.get("service") for row in ranked]
    audit.check("candidates", "entity_names", sorted(map(repr, source_services)), sorted(map(repr, by_name)))
    audit.check("candidates", "entity_count", len(ranked), len(entities))
    audit.check("candidates", "root_count", len(ranked), len(roots))

    for item in ranked:
        name = item.get("service")
        entity = by_name.get(name, {})
        root = root_by_id.get(entity.get("id"), {})
        projected = dict(root.get("diagnostic_metadata") or {})
        projected.update({"service": value(entity, "name"),
                          "rank": value(root, "rank"),
                          "score": value(root, "score")})
        comparisons(audit, "candidates", item, projected, "candidate." + str(name))
        audit.check("candidates", str(name) + ".entity_type", "service", value(entity, "type"))
        expected_confidence = value(item, "score")
        if score_profile is not None and not copy_score_to_confidence:
            expected_confidence = None
        audit.check("candidates", str(name) + ".entity_confidence",
                    expected_confidence, value(entity, "confidence"))
        expected_metadata = {k: v for k, v in item.items() if k not in {"service", "rank", "score"}}
        if score_profile is not None:
            expected_metadata["score_semantics_ref"] = semantics_ref
        actual_metadata = root.get("diagnostic_metadata")
        audit.check("unsupported_additions", str(name) + ".diagnostic_metadata",
                    expected_metadata, actual_metadata if actual_metadata is not None else {})

    context_mappings = contract.get("context_mappings", {})
    non_diagnostic = contract.get("non_diagnostic_fields", {})

    top_keys = set(raw) - set(list_keys)
    excluded_keys = set(non_diagnostic)
    preservation_keys = top_keys - excluded_keys

    audit.coverage = {
        "contract": method,
        "excluded_fields": [
            {"field": key,
             "classification": non_diagnostic[key].get("classification", "non_diagnostic"),
             "reason": non_diagnostic[key].get("reason", "Explicitly outside the USE diagnostic contract.")}
            for key in sorted(excluded_keys) if key in raw
        ],
        "source_records": {key: len(rows(raw, key)) for key in list_keys},
        "empty_evidence_categories": [key for key in list_keys if not rows(raw, key)],
        "policy": (
            "Native diagnostic values must be preserved. Canonical fields are used where available; "
            "method-specific values may be retained in diagnostic_metadata/details. Reviewed score definitions may be derived from the identified scoring rule. Values absent "
            "from the native output must not be invented solely to populate USE."
        ),
    }

    for key in sorted(preservation_keys):
        target_key = context_mappings.get(key, key)
        audit.check("context", "Raw." + key + "->USE.metadata." + target_key,
                    raw[key], value(metadata, target_key))

    metadata_allowed = {context_mappings.get(key, key) for key in preservation_keys} | GENERATED_METADATA
    if score_profile is not None:
        metadata_allowed.add("score_semantics")
    extras(audit, "unsupported_additions", metadata, metadata_allowed, "USE.metadata")
    extras(audit, "unsupported_additions", use,
           {"metadata", "incident", "entities", "root_causes", "relationships", "events", "evidence"}, "USE")
    for key, allowed in USE_ALLOWED.items():
        for index, row in enumerate(rows(use, key)):
            extras(audit, "unsupported_additions", row, allowed, f"USE.{key}[{index}]")
    incident = use.get("incident", {}) if isinstance(use.get("incident"), dict) else {}
    extras(audit, "unsupported_additions", incident,
           {"incident_id", "system", "title", "summary", "start_time", "end_time"}, "USE.incident")

    used_evidence = []

    # -------------------- relationships --------------------
    links = rows(raw, link_key) if link_key else []
    unique(audit, "structure", links, ("source", "target", "type"), "Raw.relationships")
    remaining = list(relationships)
    audit.check("relationships", "record_count", len(links), len(relationships))

    for index, link in enumerate(links):
        rel = next((row for row in remaining
                    if by_id.get(row.get("source"), {}).get("name") == link.get("source")
                    and by_id.get(row.get("target"), {}).get("name") == link.get("target")
                    and row.get("type") == link.get("type")), {})
        if rel:
            remaining.remove(rel)
        path = f"relationship[{index}]"
        audit.require("relationships", path + ".found", bool(rel), "matching endpoints and relationship type")

        refs = rel.get("evidence_ids", []) if isinstance(rel, dict) else []
        ev = next((row for row in evidence if row.get("id") in refs), {})
        if ev:
            used_evidence.append(ev)

        # Native link fields may live in evidence.details and/or relationship
        # diagnostic_metadata. The union must reproduce the native record.
        projected = {}
        projected.update(ev.get("details") or {})
        projected.update(rel.get("diagnostic_metadata") or {})
        projected.update({
            "source": by_id.get(rel.get("source"), {}).get("name", MISSING),
            "target": by_id.get(rel.get("target"), {}).get("name", MISSING),
            "type": value(rel, "type"),
        })
        comparisons(audit, "relationships", link, projected, path)

        native_extra_keys = set(link) - {"source", "target", "type", "weight", "severity"}
        extras(audit, "unsupported_additions", ev.get("details") or {}, set(link), path + ".evidence.details")
        extras(audit, "unsupported_additions", rel.get("diagnostic_metadata") or {}, native_extra_keys,
               path + ".diagnostic_metadata")

        audit.require("evidence", path + ".evidence.found", bool(ev), "relationship evidence exists")
        audit.check("evidence", path + ".type", "trace", value(ev, "type"))
        audit.check("evidence", path + ".source_entity", value(rel, "source"), value(ev, "entity_id"))
        audit.check("relationships", path + ".evidence_ids", [ev.get("id")], value(rel, "evidence_ids"))

        # No invented diagnostic strength: preserve native weight/severity only
        # when supplied by the source record; otherwise require null.
        audit.check("derived_representation", path + ".weight",
                    expected_optional(link, "weight"), value(rel, "weight"))
        linked_events = [row for row in events if ev.get("id") in row.get("evidence_ids", [])]
        audit.check("events", path + ".event_count", 1, len(linked_events))
        event = linked_events[0] if linked_events else {}
        audit.check("derived_representation", path + ".severity",
                    expected_optional(link, "severity"), value(event, "severity"))
        audit.check("events", path + ".entity_id", value(ev, "entity_id"), value(event, "entity_id"))
        audit.check("events", path + ".timestamp", value(ev, "timestamp"), value(event, "timestamp"))
        audit.check("events", path + ".evidence_ids", [ev.get("id")], value(event, "evidence_ids"))
        audit.require("readiness", path + ".title",
                      isinstance(ev.get("title"), str) and bool(ev["title"].strip()),
                      "nonempty descriptive title")
        audit.require("readiness", path + ".content",
                      isinstance(ev.get("content"), str) and bool(ev["content"].strip()),
                      "nonempty evidence narrative")
        audit.require("readiness", path + ".label",
                      isinstance(event.get("label"), str) and bool(event["label"].strip()),
                      "nonempty event label")

    # -------------------- suspicious spans --------------------
    spans = rows(raw, spec.get("spans")) if spec.get("spans") else []
    if spec.get("spans"):
        unique(audit, "structure", spans, ("traceID", "spanID"), "Raw.spans")
        span_evidence = [row for row in evidence if row.get("type") == "trace_span"]
        audit.check("evidence", "span_record_count", len(spans), len(span_evidence))
        remaining_spans = list(span_evidence)
        for index, span in enumerate(spans):
            ev = next((row for row in remaining_spans
                       if (row.get("details") or {}).get("spanID") == span.get("spanID")
                       and (row.get("details") or {}).get("traceID") == span.get("traceID")), {})
            if ev:
                remaining_spans.remove(ev)
                used_evidence.append(ev)
            path = f"span[{index}]"
            audit.require("evidence", path + ".found", bool(ev), "mapped span exists")
            comparisons(audit, "evidence", span, ev.get("details") or {}, path)
            extras(audit, "unsupported_additions", ev.get("details") or {}, set(span), path + ".details")
            audit.check("evidence", path + ".service", value(span, "service"),
                        by_id.get(ev.get("entity_id"), {}).get("name", MISSING))
            linked_events = [row for row in events if ev.get("id") in row.get("evidence_ids", [])]
            audit.check("events", path + ".event_count", 1, len(linked_events))
            event = linked_events[0] if linked_events else {}
            audit.check("derived_representation", path + ".severity",
                        expected_optional(span, "severity"), value(event, "severity"))
            audit.check("events", path + ".timestamp", value(ev, "timestamp"), value(event, "timestamp"))
            audit.check("events", path + ".evidence_ids", [ev.get("id")], value(event, "evidence_ids"))
            audit.require("readiness", path + ".title",
                          isinstance(ev.get("title"), str) and bool(ev["title"].strip()), "nonempty descriptive title")
            audit.require("readiness", path + ".content",
                          isinstance(ev.get("content"), str) and bool(ev["content"].strip()), "nonempty evidence narrative")
            audit.require("readiness", path + ".label",
                          isinstance(event.get("label"), str) and bool(event["label"].strip()), "nonempty event label")

    # -------------------- metric/rule evidence --------------------
    rules = rows(raw, spec.get("rules")) if spec.get("rules") else []
    if spec.get("rules"):
        unique(audit, "structure", rules, ("rule_id",), "Raw.rules")
        rule_evidence = [row for row in evidence if row.get("type") == "metric"]
        remaining_rules = list(rule_evidence)
        audit.check("evidence", "rule_count", len(rules), len(rule_evidence))
        for index, rule in enumerate(rules):
            ev = next((row for row in remaining_rules
                       if (row.get("details") or {}).get("rule_id") == rule.get("rule_id")), {})
            if ev:
                remaining_rules.remove(ev)
                used_evidence.append(ev)
            path = f"rule[{index}]"
            audit.require("evidence", path + ".found", bool(ev), "mapped rule exists")
            projected = dict(ev.get("details") or {})
            projected.update({"service": by_id.get(ev.get("entity_id"), {}).get("name", MISSING),
                              "timestamp": value(ev, "timestamp"),
                              "interpretation": value(ev, "content")})
            expected = dict(rule)
            expected["timestamp"] = normal_time(rule.get("timestamp"))
            audit.require("structure", path + ".raw_timestamp", expected["timestamp"] is not MISSING,
                          "finite Unix timestamp")
            comparisons(audit, "evidence", expected, projected, path)
            expected_detail_fields = set(rule) - {"service", "timestamp", "interpretation"}
            extras(audit, "unsupported_additions", ev.get("details") or {}, expected_detail_fields, path + ".details")
            linked_events = [row for row in events if ev.get("id") in row.get("evidence_ids", [])]
            audit.check("events", path + ".event_count", 1, len(linked_events))
            event = linked_events[0] if linked_events else {}
            for field, expected_value in {
                "entity_id": value(ev, "entity_id"),
                "timestamp": expected["timestamp"],
                "severity": value(rule, "rule_confidence"),
                "label": value(rule, "interpretation"),
                "evidence_ids": [ev.get("id")],
            }.items():
                audit.check("events", path + "." + field, expected_value, value(event, field))
        if rules:
            times = [normal_time(rule.get("timestamp")) for rule in rules]
            if all(t is not MISSING for t in times):
                audit.check("context", "incident.start_time", min(times), value(incident, "start_time"))
                audit.check("context", "incident.end_time", max(times), value(incident, "end_time"))

    expected_evidence_count = len(links) + len(spans) + len(rules)
    audit.check("evidence", "record_count", expected_evidence_count, len(evidence))
    audit.check("evidence", "mapped_evidence_count", expected_evidence_count, len(used_evidence))
    audit.check("events", "record_count", expected_evidence_count, len(events))

    notes = [
        "Collection names and reviewed exclusions come from contracts.py. Derived score definitions are checked against the declared export profile.",
        "Native diagnostic values are preservation-required. Values unavailable in raw output must not be invented solely to populate USE.",
        "Presentation wording is checked only for nonempty explanatory text, not against method-specific sentence templates.",
        "No model accuracy, diagnostic speedup, human comprehension or scalability claim follows from this report.",
    ]
    return audit.report(method + " Raw-to-USE Transformation Validation", raw.get("method"), raw.get("scenario"),
                        {"raw": "raw.json", "use": "use.json"}, file_sizes(raw_path, use_path),
                        {"raw_to_use_runtime_seconds": runtime}, notes)


def _validate_pattern_export(raw, use, raw_path, use_path, runtime):
    audit = Audit()
    raw = shape(audit, raw, "raw", ("patterns",), ("context",),
                {"patterns": ("position", "native", "event_descriptions")})
    patterns = raw.get("patterns")
    source_ok = (
        raw.get("export_schema_version") == "1.0"
        and all(isinstance(raw.get(k), str) and raw[k].strip() for k in ("method", "namespace"))
        and type(raw.get("case_index")) is int and raw["case_index"] > 0
        and isinstance(raw.get("context"), dict)
        and isinstance(raw["context"].get("abnormal_window_time"), str)
        and bool(raw["context"]["abnormal_window_time"].strip())
        and isinstance(patterns, list)
    )
    audit.require("structure", "raw.export", source_ok, "valid ranked pattern export envelope")
    for i, item in enumerate(patterns if isinstance(patterns, list) else [], 1):
        native = item.get("native") if isinstance(item, dict) else None
        desc = item.get("event_descriptions") if isinstance(item, dict) else None
        pair = str(native.get("events", "")).split("_") if isinstance(native, dict) else []
        score = native.get("score") if isinstance(native, dict) else None
        valid = (
            isinstance(native, dict) and isinstance(desc, dict)
            and type(item.get("position")) is int and item["position"] == i
            and type(score) in (int, float) and math.isfinite(score)
            and isinstance(native.get("pod"), str) and bool(native["pod"].strip())
            and type(native.get("deepth")) is int and native["deepth"] >= 0
            and isinstance(native.get("events"), str)
            and len(pair) == 2 and all(part.isascii() and part.isdecimal() for part in pair)
            and all(type(desc.get(k)) is int and desc[k] == int(v)
                    for k, v in zip(("source_template_id", "target_template_id"), pair))
            and all(isinstance(desc.get(k), str) for k in ("source", "target"))
        )
        audit.require("structure", f"raw.patterns[{i-1}]", valid,
                      "ordered position, pod, finite score and consistent template pair")
        source_ok = source_ok and valid

    if source_ok:
        use = use_structure(audit, use)
        extras(audit, "unsupported_additions", use, set(USE_ALLOWED) | {"metadata", "incident"}, "USE")
        for key, allowed in USE_ALLOWED.items():
            for i, record in enumerate(rows(use, key)):
                extras(audit, "unsupported_additions", record, allowed, f"USE.{key}[{i}]")

        def check(area, path, expected, record, field):
            audit.check(area, path + "." + field, expected, value(record, field))

        entities = {e["id"]: e for e in rows(use, "entities")}
        roots = rows(use, "root_causes")
        evidence = rows(use, "evidence")
        rels = rows(use, "relationships")
        pods = {p["native"]["pod"] for p in patterns}
        instances = [e for e in entities.values() if e.get("type") == "service_instance"]
        context = [e for e in entities.values() if e.get("type") == "analysis_context"]
        audit.check("entities", "entity_count", len(patterns) + len(pods) + 1, len(entities))
        audit.check("entities", "pod_names", sorted(pods), sorted(e.get("name") for e in instances))
        audit.check("entities", "analysis_context_count", 1, len(context))
        for eid, entity in entities.items():
            check("unsupported_additions", f"entity.{eid}", None, entity, "confidence")
        audit.check("candidates", "root_count", len(patterns), len(roots))
        audit.check("evidence", "evidence_count", len(patterns) + 1, len(evidence))
        audit.check("relationships", "relationship_count", len(patterns), len(rels))
        audit.check("unsupported_additions", "events", [], use.get("events"))
        metadata = use.get("metadata", {})
        check("context", "metadata", raw["method"], metadata, "source_method")
        semantics = metadata.get("score_semantics", {})
        check("presentation_contract", "score_semantics", False, semantics, "cross_method_comparable")
        check("presentation_contract", "score_semantics", "none", semantics, "display_normalisation")
        for field in ("start_time", "end_time"):
            check("unsupported_additions", "incident", None, use.get("incident"), field)

        def exactly_one(area, path, matches):
            audit.check(area, path + ".record_count", 1, len(matches))
            return matches[0] if len(matches) == 1 else {}

        ctx = exactly_one("context", "context_evidence", [e for e in evidence if e.get("type") == "rca_context"])
        check("references", "context_evidence", context[0]["id"] if len(context) == 1 else None, ctx, "entity_id")
        audit.check("context", "context_evidence.details",
                    {"native_export_context": {k: v for k, v in raw.items() if k != "patterns"}},
                    value(ctx, "details"))

        for index, pattern in enumerate(patterns):
            path = f"patterns[{index}]"
            native = pattern["native"]
            root = roots[index] if index < len(roots) else {}
            eid = root.get("entity_id")
            check("entities", path + ".entity", "diagnostic_pattern", entities.get(eid), "type")
            check("candidates", path, pattern["position"], root, "rank")
            check("candidates", path, native["score"], root, "score")
            audit.check("candidates", path + ".diagnostic_metadata",
                        {"native_pattern": native, "native_position": pattern["position"],
                         "rank_semantics": "native_pattern_list_position",
                         "event_descriptions": pattern["event_descriptions"]},
                        value(root, "diagnostic_metadata"))
            ev = exactly_one("evidence", path + ".evidence",
                             [e for e in evidence if e.get("entity_id") == eid and e.get("type") == "diagnostic_pattern"])
            check("evidence", path + ".evidence", {"native_export_pattern": pattern}, ev, "details")
            rel = exactly_one("relationships", path + ".association", [r for r in rels if r.get("source") == eid])
            target = entities.get(rel.get("target"))
            check("relationships", path + ".target", "service_instance", target, "type")
            check("relationships", path + ".target", native["pod"], target, "name")
            check("relationships", path + ".association", "associated_with", rel, "type")
            check("references", path + ".association", [ev.get("id")], rel, "evidence_ids")
            check("unsupported_additions", path + ".association", None, rel, "weight")
            extras(audit, "unsupported_additions", rel, USE_ALLOWED["relationships"] - {"diagnostic_metadata"}, path)
        for i, e in enumerate(evidence):
            check("unsupported_additions", f"evidence[{i}]", None, e, "timestamp")
    else:
        audit.invalid_input = True
    report = audit.report("Ranked pattern export to USE", raw.get("method"),
                          use.get("metadata", {}).get("scenario_name") if isinstance(use, dict) else None,
                          {"raw": "raw.json", "use": "use.json"}, file_sizes(raw_path, use_path),
                          {"raw_to_use_runtime_seconds": runtime},
                          ["Profile: ranked pattern export 1.0. Nested record comparisons count as one check each.",
                           "No benchmark ranking, RCA accuracy, full UI rendering or practitioner benefit assessed.",
                           "Check counts are not comparable across mapping profiles and are not a field-level TC or UAR denominator."])
    report["mapping_profile"] = "ranked_pattern_export_1.0"
    return report


SAVED_PATH_EDGE = re.compile(r' --([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)--> ')


def _validate_saved_causal_record(raw, use, raw_path, use_path, runtime):
    audit = Audit()
    valid = isinstance(raw, dict) and isinstance(raw.get('cand'), list)
    audit.require('structure', 'Raw.cand', valid, 'native record with explicit candidate list')
    if not valid:
        audit.invalid_input = True
        raw = {'cand': []}
    use = use_structure(audit, use)
    entities = {e['id']: e for e in use['entities']}
    roots, evidence = use['root_causes'], use['evidence']
    candidates = raw['cand']
    audit.check('candidates', 'candidate_count', len(candidates), len(roots))
    audit.check('evidence', 'evidence_count', len(candidates) + 1, len(evidence))
    audit.check('unsupported_additions', 'events', [], use['events'])
    audit.check('presentation_contract', 'source_method', 'CauseLens', use['metadata'].get('source_method'))
    audit.check('presentation_contract', 'score_normalisation', 'none', use['metadata'].get('score_semantics', {}).get('display_normalisation'))
    contexts = [e for e in evidence if e.get('type') == 'evaluation_context']
    audit.check('context', 'context_count', 1, len(contexts))
    if contexts:
        audit.check('context', 'native_record_context', {k:v for k,v in raw.items() if k!='cand'}, contexts[0].get('details',{}).get('native_record_context'))
    expected_nodes = set()
    expected_edges = []
    for i,candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            audit.invalid_input = True
            audit.require('structure', f'cand[{i}]', False, 'candidate object')
            continue
        for key in ('ntype','name','id','score'):
            audit.require('structure', f'cand[{i}].{key}', key in candidate, 'required field')
        score = candidate.get('score')
        valid_score = type(score) in (int,float) and math.isfinite(score)
        audit.require('structure', f'cand[{i}].score_finite', valid_score, 'finite numeric score')
        if not valid_score:
            audit.invalid_input = True
        expected_nodes.add((candidate.get('ntype'), candidate.get('name')))
        root = roots[i] if i < len(roots) else {}
        node = entities.get(root.get('entity_id'), {})
        audit.check('entities', f'cand[{i}].name', candidate.get('name'), node.get('name'))
        audit.check('entities', f'cand[{i}].type', candidate.get('ntype'), node.get('type'))
        audit.check('candidates', f'cand[{i}].rank', i+1, root.get('rank'))
        audit.check('candidates', f'cand[{i}].score', score, root.get('score'))
        audit.check('candidates', f'cand[{i}].metadata', {'native_candidate':candidate,'native_position':i+1}, root.get('diagnostic_metadata'))
        matches = [e for e in evidence if e.get('type')=='native_diagnostic_candidate' and e.get('entity_id')==root.get('entity_id')]
        audit.check('evidence', f'cand[{i}].evidence_count', 1, len(matches))
        ev = matches[0] if len(matches)==1 else {}
        details = ev.get('details',{})
        audit.check('evidence', f'cand[{i}].native_candidate', candidate, details.get('native_candidate'))
        path = candidate.get('path')
        audit.check('evidence', f'cand[{i}].content', path if path else 'No native explanation path supplied.', ev.get('content'))
        if path:
            parts = SAVED_PATH_EDGE.split(path)
            nodes = [re.fullmatch(r'([^:]+): (.+)', x) for x in parts[::2]]
            if all(nodes):
                parsed = [(m[1],m[2]) for m in nodes]
                if len(parsed) > 1:
                    expected_nodes.update(parsed)
                audit.check('derived_representation',f'cand[{i}].parse_status','parsed',details.get('path_parse_status'))
                for j, weight in enumerate(parts[1::2]):
                    expected_edges.append((parsed[j],parsed[j+1],float(weight),ev.get('id')))
            else:
                audit.check('derived_representation',f'cand[{i}].parse_status','unparsed',details.get('path_parse_status'))
        else:
            audit.check('derived_representation',f'cand[{i}].parse_status','unavailable',details.get('path_parse_status'))
    actual_nodes = [(e.get('type'),e.get('name')) for e in use['entities'] if e.get('type')!='analysis_context']
    audit.check('entities','diagnostic_entity_inventory',sorted(expected_nodes),sorted(actual_nodes))
    context_nodes = [e for e in use['entities'] if e.get('type')=='analysis_context']
    audit.check('context','context_entity_count',1,len(context_nodes))
    if contexts and context_nodes:
        audit.check('references','context_entity_link',context_nodes[0]['id'],contexts[0].get('entity_id'))
    actual_edges=[]
    for i,edge in enumerate(use['relationships']):
        source=entities.get(edge.get('source'),{});target=entities.get(edge.get('target'),{})
        audit.check('relationships',f'edge[{i}].type','model_inferred_causal_effect',edge.get('type'))
        for evid in edge.get('evidence_ids',[]):
            actual_edges.append(((source.get('type'),source.get('name')),(target.get('type'),target.get('name')),edge.get('weight'),evid))
        audit.require('references',f'edge[{i}].evidence_nonempty',bool(edge.get('evidence_ids')), 'one or more supporting native paths')
    audit.check('relationships','edge_inventory',sorted(expected_edges,key=repr),sorted(actual_edges,key=repr))
    audit.check('relationships','edge_count',len({(x[0],x[1]) for x in expected_edges}),len(use['relationships']))
    for i,e in enumerate(evidence):audit.check('unsupported_additions',f'evidence[{i}].timestamp',None,e.get('timestamp'))
    for i,e in enumerate(use['entities']):audit.check('unsupported_additions',f'entity[{i}].confidence',None,e.get('confidence'))
    for key in ('start_time','end_time'):audit.check('unsupported_additions','incident.'+key,None,use['incident'].get(key))
    report=audit.report('CauseLens native record to USE','CauseLens',use['metadata'].get('scenario_name'),
        {'raw':str(raw_path),'use':str(use_path)},file_sizes(raw_path,use_path),{'raw_to_use_runtime_seconds':runtime},
        ['Profile causelens_saved_record 1.0. Check counts include record and nested comparisons, not field TC or UAR denominators.',
         'Model paths are inferred explanations. Case timestamps and fault labels remain evaluation context.',
         'Whole source aggregate metrics are archived separately, outside this selected record contract.'])
    report['mapping_profile']='causelens_saved_record_1.0'
    return report


def validate_raw_to_use(method, raw, use, raw_path, use_path, runtime):
    """Audit raw to USE through the profile declared in the mapping contract."""
    profile = RAW_MAPPING_PROFILES.get(method)
    if profile is None:
        return _validate_service_ranking(method, raw, use, raw_path, use_path, runtime)
    profiles = {"ranked_pattern_export": _validate_pattern_export,
                "saved_causal_record": _validate_saved_causal_record}
    return profiles[profile](raw, use, raw_path, use_path, runtime)
