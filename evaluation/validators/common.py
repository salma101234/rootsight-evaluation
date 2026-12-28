"""Evaluation specification v2: independent checks, no runtime imports."""
import hashlib
import math
from collections import Counter
from datetime import datetime, timezone

MISSING = object()
SPEC_VERSION = "5.0"


def same(a, b):
    if a is MISSING or b is MISSING:
        return a is b
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def value(item, key):
    return item.get(key, MISSING) if isinstance(item, dict) else MISSING


def printable(v):
    return {"missing": True} if v is MISSING else v


CRITERIA = ("transformation_correctness", "information_preservation")
DIMENSION_CRITERIA = {
    "structure": ("transformation_correctness",),
    "references": ("transformation_correctness",),
    "candidates": ("information_preservation", "transformation_correctness"),
    "entities": ("information_preservation", "transformation_correctness"),
    "root_causes": ("information_preservation", "transformation_correctness"),
    "relationships": ("information_preservation", "transformation_correctness"),
    "evidence": ("information_preservation", "transformation_correctness"),
    "events": ("information_preservation", "transformation_correctness"),
    "context": ("information_preservation", "transformation_correctness"),
    "unsupported_additions": ("transformation_correctness",),
    "unmapped_source_fields": ("information_preservation",),
    "derived_representation": ("transformation_correctness",),
    "presentation_contract": ("transformation_correctness",),
    "derived_provenance": (),
    "readiness": ("transformation_correctness",),
}

class Audit:
    def __init__(self):
        self.details = []
        self.invalid_input = False
        self.coverage = {}

    def check(self, area, path, expected, actual):
        match = same(expected, actual)
        self.details.append({"dimension": area, "kind": "comparison", "path": path, "expected": printable(expected),
                             "actual": printable(actual), "match": match})
        return match

    def require(self, area, path, condition, reason):
        self.details.append({"dimension": area, "kind": "assertion", "path": path, "expected": reason,
                             "actual": bool(condition), "match": bool(condition)})

    def report(self, title, method, scenario, files, measurements, performance, notes=None):
        for row in self.details:
            row["criteria"] = list(DIMENSION_CRITERIA.get(row["dimension"], ("transformation_correctness",)))
            row["mandatory"] = bool(row["criteria"])
            row["severity"] = "FAIL" if row["mandatory"] else "ADVISORY"
        mandatory = [r for r in self.details if r["mandatory"]]
        advisory = [r for r in self.details if not r["mandatory"]]
        criteria = {}
        for criterion in CRITERIA:
            relevant = [r for r in self.details if criterion in r["criteria"]]
            failed = sum(not r["match"] for r in relevant)
            criteria[criterion] = {"status": "FAIL" if failed else "PASS" if relevant else "NOT APPLICABLE",
                                   "total_checks": len(relevant), "failed_checks": failed}
        overall = "INVALID INPUT" if self.invalid_input else "FAIL" if any(not r["match"] for r in mandatory) else "PASS" if mandatory else "ERROR"
        if self.invalid_input:
            for criterion in ("information_preservation",):
                criteria[criterion]["status"] = "NOT ASSESSED"
        validation = {}
        for area in dict.fromkeys(row["dimension"] for row in self.details):
            rows = [row for row in self.details if row["dimension"] == area]
            correct = sum(row["match"] for row in rows)
            validation[area] = {"expected_field_checks": len(rows), "correct_field_checks": correct,
                                "check_pass_rate": round(100 * correct / len(rows), 4),
                                "failed_checks": len(rows) - correct,
                                "mandatory": any(r["mandatory"] for r in rows),
                                "status": "PASS" if correct == len(rows) else "FAIL" if any(r["mandatory"] for r in rows) else "ADVISORY", "details": rows}
        checks = {area: data["status"] == "PASS" for area, data in validation.items() if data["mandatory"]}
        return {"validation_type": title, "specification_version": SPEC_VERSION,
                "validated_at_utc": datetime.now(timezone.utc).isoformat(),
                "method": method, "scenario": scenario, "source_files": files,
                "validation": validation, "file_measurements": measurements, "performance": performance,
                "scope_notes": notes or [],
                "criteria": criteria, "coverage": self.coverage,
                "findings": [r for r in mandatory if not r["match"]],
                "advisories": [r for r in advisory if not r["match"]],
                "explanation_readiness": {"status": "NOT ASSESSED", "reason": "Separate final SEG assessment required."},
                "summary": {"total_checks": len(mandatory),
                            "failed_checks": sum(not row["match"] for row in mandatory),
                            "advisory_checks": len(advisory),
                            "advisory_findings": sum(not row["match"] for row in advisory)},
                "status": {"checks": checks, "overall_status": overall}}


def rows(data, key):
    found = data.get(key, []) if isinstance(data, dict) else []
    return [row for row in found if isinstance(row, dict)] if isinstance(found, list) else []


def identifier(row, fields):
    values = tuple(row.get(field) for field in fields)
    return values if all(isinstance(v, (str, int, float)) and not isinstance(v, bool) for v in values) else None


def unique(audit, area, records, fields, path):
    ids = [identifier(row, fields) for row in records]
    duplicates = [repr(key) for key, count in Counter(ids).items() if count > 1]
    audit.require(area, path + ".unique", not duplicates, "unique record identifiers")
    audit.require(area, path + ".identifiers", None not in ids, "valid record identifiers")
    return {identifier(row, fields): row for row in records}


def shape(audit, data, name, lists, objects, required_fields):
    if not isinstance(data, dict):
        audit.invalid_input = True
    audit.require("structure", name, isinstance(data, dict), "JSON object")
    data = data if isinstance(data, dict) else {}
    for key in objects:
        audit.require("structure", name + "." + key, isinstance(data.get(key), dict), "required object")
    for key in lists:
        collection = data.get(key)
        audit.require("structure", name + "." + key, isinstance(collection, list), "required list, including an explicit empty list")
        if not isinstance(collection, list):
            continue
        for i, row in enumerate(collection):
            path = f"{name}.{key}[{i}]"
            audit.require("structure", path, isinstance(row, dict), "record must be an object")
            if not isinstance(row, dict):
                continue
            for field in required_fields.get(key, []):
                audit.require("structure", path + "." + field, field in row, "required field is present")
    return data


USE_LISTS = ("entities", "root_causes", "relationships", "events", "evidence")
USE_FIELDS = {"entities": ("id", "name", "type"), "root_causes": ("entity_id", "rank", "score"),
              "relationships": ("source", "target", "type", "evidence_ids"),
              "events": ("id", "entity_id", "timestamp", "label", "evidence_ids"),
              "evidence": ("id", "entity_id", "type", "timestamp", "title", "content")}
USE_ALLOWED = {"entities": {"id", "name", "type", "confidence"},
               "root_causes": {"entity_id", "rank", "score", "diagnostic_metadata"},
               "relationships": {"source", "target", "type", "weight", "evidence_ids", "diagnostic_metadata"},
               "events": {"id", "entity_id", "timestamp", "severity", "label", "evidence_ids"},
               "evidence": {"id", "entity_id", "type", "timestamp", "title", "content", "details"}}


def use_structure(audit, use):
    use = shape(audit, use, "USE", USE_LISTS, ("metadata", "incident"), USE_FIELDS)
    metadata = use.get("metadata", {}) if isinstance(use.get("metadata"), dict) else {}
    incident = use.get("incident", {}) if isinstance(use.get("incident"), dict) else {}
    for field in ("schema_version", "source_method", "scenario_name", "generated_at"):
        audit.require("structure", "USE.metadata." + field, isinstance(metadata.get(field), str) and bool(metadata[field]), "required nonempty metadata string")
    if "provenance" in metadata:
        audit.require("structure", "USE.metadata.provenance", isinstance(metadata.get("provenance"), dict), "optional provenance must be an object when present")
    provenance = metadata.get("provenance", {}) if isinstance(metadata.get("provenance"), dict) else {}
    if "scenario_id" in provenance:
        audit.check("references", "USE.metadata.provenance.scenario_id", value(metadata, "scenario_name"), value(provenance, "scenario_id"))
    for field in ("incident_id", "system", "title", "summary", "start_time", "end_time"):
        audit.require("structure", "USE.incident." + field, field in incident, "required incident field; unknown times may be null")
    entities = rows(use, "entities")
    unique(audit, "structure", entities, ("id",), "USE.entities")
    unique(audit, "structure", rows(use, "root_causes"), ("entity_id",), "USE.root_causes")
    unique(audit, "structure", rows(use, "events"), ("id",), "USE.events")
    unique(audit, "structure", rows(use, "evidence"), ("id",), "USE.evidence")
    ids = {row.get("id") for row in entities if isinstance(row.get("id"), str)}
    evidence_ids = {row.get("id") for row in rows(use, "evidence") if isinstance(row.get("id"), str)}
    for key in USE_LISTS:
        for i, row in enumerate(rows(use, key)):
            path = f"USE.{key}[{i}]"
            for field in (("source", "target") if key == "relationships" else ("entity_id",) if key != "entities" else ()):
                audit.require("references", path + "." + field, row.get(field) in ids, "reference to an existing entity")
            for field in ("id", "entity_id", "source", "target"):
                if field in row:
                    audit.require("structure", path + "." + field + ".nonempty", isinstance(row[field], str) and bool(row[field]), "nonempty string identifier")
            if "evidence_ids" in row:
                refs = row["evidence_ids"]
                audit.require("references", path + ".evidence_ids", isinstance(refs, list) and all(isinstance(ref, str) and ref in evidence_ids for ref in refs), "valid evidence references")
            for field in ("score", "confidence", "severity", "weight"):
                if field in row and row[field] is not None:
                    v = row[field]
                    audit.require("structure", path + "." + field + ".numeric", isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v), "finite numeric value")
            if "rank" in row and row["rank"] is not None:
                audit.require("structure", path + ".rank.integer", type(row["rank"]) is int and row["rank"] > 0, "positive integer rank")
    for key, fields in {"entities": ("name", "type"), "events": ("label",), "evidence": ("title", "type")}.items():
        for i, record in enumerate(rows(use, key)):
            for field in fields:
                audit.require("readiness", f"USE.{key}[{i}].{field}",
                              isinstance(record.get(field), str) and bool(record[field].strip()),
                              "required explanation text is a nonempty string")
    return use


def extras(audit, area, record, allowed, path):
    audit.check(area, path + ".unsupported_fields", [], sorted(set(record) - set(allowed)))


def compare_records(audit, area, source, target, mapping, source_ids, target_ids, path, defaults=None, optional=()):
    defaults = defaults or {}
    index = unique(audit, "structure", target, target_ids, "SEG." + path)
    audit.check(area, path + ".record_count", len(source), len(target))
    expected_ids = [identifier(row, source_ids) for row in source]
    audit.check(area, path + ".identifiers", sorted(map(repr, expected_ids)), sorted(map(repr, index)))
    for item in source:
        key = identifier(item, source_ids)
        actual = index.get(key, {})
        record_path = path + "." + repr(key)
        audit.require(area, record_path + ".found", bool(actual), "mapped record exists")
        for left, right in mapping.items():
            expected = item.get(left, defaults.get(left, MISSING))
            if left in optional and expected is MISSING:
                # Null signifies an absent optional field; it is not a diagnostic value.
                audit.require(area, record_path + "." + right + ".absent", right not in actual or actual[right] is None, "absent source optional field remains absent or null")
            else:
                audit.check(area, record_path + "." + left + "->" + right, expected, value(actual, right))
        extras(audit, "unmapped_source_fields", item, mapping, record_path + ".source")
    return index


def file_sizes(source, target):
    a, b = source.stat().st_size, target.stat().st_size
    return {"source_json_size_bytes": a, "target_json_size_bytes": b,
            "size_ratio_target_to_source": round(b / a, 4) if a else None,
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "target_sha256": hashlib.sha256(target.read_bytes()).hexdigest()}
