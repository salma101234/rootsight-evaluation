"""Run EQ3 retrieval checks from the project root.

    python -m evaluation.validators.compare_eq3 --model tracediag
    python -m evaluation.validators.compare_eq3 --model tracediag --neighbourhood-source frontendservice

Presets use the EQ2 case manifest and the selected regenerated EQ2 batch.
Use explicit input paths for custom lookups.
"""


import argparse
import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path



PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = PROJECT_ROOT / "evaluation/evaluation-results/eq3"
DEFAULT_BATCH = PROJECT_ROOT / "evaluation/evaluation-results/eq2/run-03pn2_1y"
PILOTS = {
    "tracediag": {"relationship_key": "causal_links", "source": "frontendservice",
                  "target": "checkoutservice"},
    "slim": {"service": "adservice"},
    "nezha": {"position": 1, "candidate_key": "patterns",
              "evidence_key": "native_export_pattern"},
    "causelens": {"position": 1, "candidate_key": "cand",
                  "evidence_key": "native_candidate"},
}


def pilot_paths(model, batch, parser):
    manifest = Path(__file__).with_name("eq2-case-manifest.json")
    try:
        cases = json.loads(manifest.read_text(encoding="utf-8-sig"))["cases"]
        matches = [case for case in cases if case["model"] == model and case["set"] == "pilot"]
        if len(matches) != 1:
            parser.error(f"Expected one manifest pilot for {model}; found {len(matches)}.")
        case = matches[0]
        raw, use = (
            PROJECT_ROOT / case["inputs"][name]["project_path"]
            for name in ("raw.json", "use.json")
        )
        seg = batch / model / case["case"] / "seg.json"
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.error(f"Could not load the EQ2 manifest: {error}")
    for path in (raw, use, seg):
        if not path.is_file():
            parser.error(f"Missing EQ3 input: {path}")
    return raw, use, seg

def index_objects(value, path=()):
    """Yield JSON objects with their original paths."""
    if isinstance(value, dict):
        yield path, value
        for key, child in value.items():
            yield from index_objects(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from index_objects(child, (*path, index))


def matches_pair(record, source, target):
    return (record.get("source"), record.get("target")) == (source, target)


def compare_rule_evidence(raw, seg, service, parser):
    expected_ids = sorted(
        rule["rule_id"] for rule in raw["triggered_rules"]
        if rule["service"] == service
    )
    if not expected_ids:
        parser.error("Select a service with triggered rules in the raw output.")

    baseline_matches = [
        {"path": path, "rule_id": record["rule_id"]}
        for path, record in index_objects(raw)
        if record.get("service") == service and "rule_id" in record
    ]
    candidates = [
        row for row in seg["attributes"]["ranked_root_causes"]
        if row["entity_name"] == service
    ]
    candidate_id = candidates[0]["entity_id"] if len(candidates) == 1 else None
    linked_records = [
        {"evidence_id": link["evidence_id"], "rule_id": link["details"]["rule_id"]}
        for link in seg["evidence_links"]
        if candidate_id is not None and link["linked_entity"] == candidate_id
        and link["evidence_type"] == "metric" and "rule_id" in link["details"]
    ]

    baseline_pass = sorted(row["rule_id"] for row in baseline_matches) == expected_ids
    rootsight_pass = sorted(row["rule_id"] for row in linked_records) == expected_ids
    print(json.dumps({
        "scenario": raw.get("scenario"),
        "operation": "retrieve_metric_evidence",
        "service": service,
        "expected_rule_ids": expected_ids,
        "generic_baseline": {
            "status": "PASS" if baseline_pass else "FAIL",
            "matches": baseline_matches,
        },
        "rootsight": {
            "status": "PASS" if rootsight_pass else "FAIL",
            "linked_records": linked_records,
        },
    }, indent=2))
    return 0 if baseline_pass and rootsight_pass else 1


def compare_ranked_evidence(raw, seg, position, collection, evidence_key, parser):
    source_records = raw.get(collection)
    if not isinstance(source_records, list) or not 1 <= position <= len(source_records):
        parser.error("Select a valid one-based position in the raw candidate collection.")
    expected = source_records[position - 1]
    source_path = (collection, position - 1)
    indexed = dict(index_objects(raw))
    baseline = indexed.get(source_path)
    candidates = [
        row for row in seg["attributes"]["ranked_root_causes"]
        if row["rank"] == position
    ]
    linked = []
    if len(candidates) == 1:
        linked = [
            {"evidence_id": link["evidence_id"], "record": link["details"][evidence_key]}
            for link in seg["evidence_links"]
            if link["linked_entity"] == candidates[0]["entity_id"]
            and evidence_key in link["details"]
        ]
    baseline_pass = baseline == expected
    rootsight_pass = [item["record"] for item in linked] == [expected]
    print(json.dumps({
        "scenario": seg["metadata"].get("scenario_name"),
        "operation": "retrieve_ranked_finding_evidence",
        "position": position,
        "expected": expected,
        "generic_baseline": {
            "status": "PASS" if baseline_pass else "FAIL",
            "path": source_path,
            "record": baseline,
        },
        "rootsight": {
            "status": "PASS" if rootsight_pass else "FAIL",
            "linked_records": linked,
        },
    }, indent=2))
    return 0 if baseline_pass and rootsight_pass else 1


def query_neighbourhood(model, source, *, graph=False):
    """Return outgoing relationships with resolved evidence from USE or SEG."""
    entities = model["nodes"] if graph else model["entities"]
    relationships = model["edges"] if graph else model["relationships"]
    evidence = model["evidence_links"] if graph else model["evidence"]
    name_key = "label" if graph else "name"
    type_key = "relationship_type" if graph else "type"
    evidence_key = "evidence_id" if graph else "id"
    names = {entity["id"]: entity[name_key] for entity in entities}
    details = {record[evidence_key]: record["details"] for record in evidence}
    return [
        {
            "source": names[relationship["source"]],
            "target": names[relationship["target"]],
            "type": relationship[type_key],
            "evidence": [details.get(ref) for ref in relationship["evidence_ids"]],
        }
        for relationship in relationships
        if names.get(relationship["source"]) == source
    ]


def native_relationship(record):
    return {
        "source": record["source"],
        "target": record["target"],
        "type": record["type"],
        "evidence": [record],
    }


def compare_neighbourhood(raw, use, seg, source, collection, parser):
    source_relationships = raw.get(collection)
    if not isinstance(source_relationships, list):
        parser.error(f"Raw JSON must contain a relationship list at {collection!r}.")
    expected = [
        native_relationship(record) for record in source_relationships
        if record["source"] == source
    ]
    native = [
        native_relationship(record) for path, record in index_objects(raw)
        if len(path) == 2 and path[0] == collection and record.get("source") == source
    ]
    results = {
        "B1_native": native,
        "B2_use": query_neighbourhood(use, source),
        "B3_seg": query_neighbourhood(seg, source, graph=True),
    }
    # Canonicalise the outer result order while retaining multiplicity.
    expected_keys = sorted(json.dumps(row, sort_keys=True) for row in expected)
    report = {
        name: {
            "status": "PASS" if sorted(
                json.dumps(row, sort_keys=True) for row in rows
            ) == expected_keys else "FAIL",
            "relationships": rows,
        }
        for name, rows in results.items()
    }
    print(json.dumps({
        "scenario": raw.get("scenario"),
        "operation": "retrieve_outgoing_neighbourhood",
        "source": source,
        "expected": expected,
        "configurations": report,
    }, indent=2))
    return int(any(result["status"] == "FAIL" for result in report.values()))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--model", type=str.lower, choices=PILOTS, help="Select a saved pilot")
    parser.add_argument("--eq2-run-dir", type=Path, default=DEFAULT_BATCH,
                        help="EQ2 batch directory containing regenerated SEG files.")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report-label", choices=PILOTS,
                        help="Model label for explicit input paths.")
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--seg", type=Path)
    parser.add_argument("--use", type=Path, help="USE input for the three configuration comparison")
    parser.add_argument("--neighbourhood-source", help="Retrieve all outgoing relationships for this entity")
    parser.add_argument("--relationship-key", default=None,
                        help="Raw relationship collection used to establish the expected answer")
    parser.add_argument("--source")
    parser.add_argument("--target")
    parser.add_argument("--service", help="Retrieve metric rule evidence for a ranked service")
    parser.add_argument("--position", type=int, help="Retrieve evidence for this one-based position")
    parser.add_argument("--candidate-key", help="Raw candidate collection for position lookup")
    parser.add_argument("--evidence-key", help="SEG evidence details field holding the source record")
    args = parser.parse_args()

    if args.model:
        manual = ("raw", "use", "seg", "relationship_key", "source", "target",
                  "service", "position", "candidate_key", "evidence_key")
        if any(getattr(args, name) is not None for name in manual):
            parser.error("Use either --model or explicit input and lookup options.")
        options = PILOTS[args.model]
        args.raw, pilot_use, args.seg = pilot_paths(args.model, args.eq2_run_dir, parser)
        if args.neighbourhood_source is not None:
            if "relationship_key" not in options:
                parser.error("This model preset has no native service relationship lookup.")
            args.use = pilot_use
            args.relationship_key = options["relationship_key"]
        else:
            for name, value in options.items():
                setattr(args, name, value)
    elif args.raw is None or args.seg is None:
        parser.error("Supply --model or both --raw and --seg.")
    if args.relationship_key is None:
        args.relationship_key = "causal_links"

    output = io.StringIO()
    errors = io.StringIO()
    with redirect_stdout(output), redirect_stderr(errors):
        try:
            status = compare(args, parser)
        except SystemExit as error:
            status = error.code
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"{type(error).__name__}: {error}", file=errors)
            status = 1

    report = json.loads(output.getvalue()) if output.getvalue() else {
        "status": "ERROR",
        "message": errors.getvalue().strip(),
    }
    report["inputs"] = {
        "model": args.model,
        "raw": args.raw.as_posix(),
        "seg": args.seg.as_posix(),
        "use": args.use.as_posix() if args.use is not None else None,
    }
    label = args.model or args.report_label or "custom"
    if args.neighbourhood_source is not None:
        task = "neighbourhood"
    elif args.position is not None:
        task = "ranked-finding-evidence"
    elif args.service is not None:
        task = "metric-evidence"
    else:
        task = "relationship"
    folder = args.output_dir / label
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%fZ")
    output_path = folder / f"{label}-{task}-{stamp}.json"
    output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"Saved: {output_path}", file=sys.stderr)
    return status


def compare(args, parser):
    if (args.use is None) != (args.neighbourhood_source is None):
        parser.error("--use and --neighbourhood-source must be supplied together.")
    if args.neighbourhood_source is not None and any(
        value is not None for value in (args.position, args.service, args.source, args.target)
    ):
        parser.error("Neighbourhood lookup is a separate operation.")

    if args.position is not None:
        if any(v is not None for v in (args.service, args.source, args.target)):
            parser.error("Position lookup is separate from service and relationship lookups.")
        if not args.candidate_key or not args.evidence_key:
            parser.error("Position lookup requires --candidate-key and --evidence-key.")
    elif args.candidate_key is not None or args.evidence_key is not None:
        parser.error("--candidate-key and --evidence-key require --position.")

    raw = json.loads(args.raw.read_text(encoding="utf-8"))
    seg = json.loads(args.seg.read_text(encoding="utf-8"))

    if args.neighbourhood_source is not None:
        use = json.loads(args.use.read_text(encoding="utf-8"))
        return compare_neighbourhood(
            raw, use, seg, args.neighbourhood_source, args.relationship_key, parser
        )

    if args.position is not None:
        return compare_ranked_evidence(
            raw, seg, args.position, args.candidate_key, args.evidence_key, parser
        )
    if args.service is not None:
        if args.source is not None or args.target is not None:
            parser.error("Use --service by itself or supply both --source and --target.")
        if not isinstance(raw.get("triggered_rules"), list):
            parser.error("Metric evidence lookup requires a triggered_rules list.")
        return compare_rule_evidence(raw, seg, args.service, parser)
    if args.source is None or args.target is None:
        parser.error("Supply both --source and --target for relationship lookup.")

    relationships = raw.get(args.relationship_key)
    if not isinstance(relationships, list):
        parser.error(f"Raw JSON must contain a relationship list at {args.relationship_key!r}.")

    expected = [
        record for record in relationships
        if matches_pair(record, args.source, args.target)
    ]
    if len(expected) != 1:
        parser.error("Select a service pair with exactly one relationship in the raw source.")

    baseline = [
        {"path": path, "record": record}
        for path, record in index_objects(raw)
        if matches_pair(record, args.source, args.target)
    ]

    labels = {node["id"]: node["label"] for node in seg["nodes"]}
    evidence = {link["evidence_id"]: link["details"] for link in seg["evidence_links"]}
    edges = [
        edge for edge in seg["edges"]
        if (labels.get(edge["source"]), labels.get(edge["target"]))
        == (args.source, args.target)
    ]
    expected_relationship = expected[0]
    rootsight_pass = len(edges) == 1 and (
        edges[0]["relationship_type"] == expected_relationship["type"]
        and [evidence.get(ref) for ref in edges[0]["evidence_ids"]] == expected
    )
    baseline_pass = [item["record"] for item in baseline] == expected

    print(json.dumps({
        "scenario": raw.get("scenario"),
        "expected": expected_relationship,
        "generic_baseline": {
            "status": "PASS" if baseline_pass else "FAIL",
            "matches": baseline,
        },
        "rootsight": {
            "status": "PASS" if rootsight_pass else "FAIL",
            "edges": edges,
            "linked_records": [
                evidence.get(ref) for edge in edges for ref in edge["evidence_ids"]
            ],
        },
    }, indent=2))
    return 0 if baseline_pass and rootsight_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
