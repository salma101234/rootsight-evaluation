"""One USE to SEG specification used by every RCA method."""
import json
from .common import Audit, compare_records, extras, file_sizes, rows, shape, use_structure, value


def relationship_multiset(records, mapping):
    """Compare relationship values independently of list order, retaining repeats."""
    projected = []
    for record in records:
        fields = {
            field: record.get(key)
            for field, key in mapping.items()
            if field != "diagnostic_metadata" or key in record
        }
        projected.append(json.dumps(fields, sort_keys=True))
    return sorted(projected)


def validate_use_to_seg(use, seg, use_path, seg_path, runtime):
    audit = Audit()
    use = use_structure(audit, use)
    seg = shape(audit, seg, "SEG", ("nodes", "edges", "evidence_links"),
                ("metadata", "incident", "attributes"),
                {"nodes": ("id", "label", "entity_type", "rank", "score"),
                 "edges": ("source", "target", "relationship_type", "evidence_ids"),
                 "evidence_links": ("evidence_id", "linked_entity", "evidence_type", "timestamp", "title", "content")})
    attributes = seg.get("attributes", {}) if isinstance(seg.get("attributes"), dict) else {}
    shape(audit, attributes, "SEG.attributes", ("ranked_root_causes", "timeline_events", "relationships"), (), {})
    extras(audit, "unsupported_additions", seg,
           {"seg_type", "metadata", "incident", "nodes", "edges", "evidence_links", "attributes"}, "SEG")
    extras(audit, "unsupported_additions", attributes,
           {"ranked_root_causes", "timeline_events", "relationships", "validation_report"}, "SEG.attributes")
    audit.check("structure", "SEG.seg_type", "StructuredExplanationGraph", value(seg, "seg_type"))
    for field in ("metadata", "incident"):
        audit.check("context", field, value(use, field), value(seg, field))
    entity_map = {row.get("id"): row for row in rows(use, "entities")}
    roots = {row.get("entity_id"): row for row in rows(use, "root_causes")}
    nodes = compare_records(audit, "entities", rows(use, "entities"), rows(seg, "nodes"),
                            {"id": "id", "name": "label", "type": "entity_type", "confidence": "confidence"},
                            ("id",), ("id",), "nodes", {"confidence": None})
    for entity in rows(use, "entities"):
        node = nodes.get((entity.get("id"),), {})
        root = roots.get(entity.get("id"), {})
        rank, score = root.get("rank"), root.get("score")
        audit.check("root_causes", "node." + str(entity.get("id")) + ".rank", rank, value(node, "rank"))
        audit.check("root_causes", "node." + str(entity.get("id")) + ".score", score, value(node, "score"))
        audit.check("derived_representation", "node." + str(entity.get("id")) + ".type", "ExplanationNode", value(node, "type"))
        expected_role = "context"
        if entity.get("id") in roots:
            expected_role = "root_cause_candidate" if rank == 1 else "candidate"
        audit.check("derived_representation", "node." + str(entity.get("id")) + ".role",
                    expected_role, value(node, "role"))
        extras(audit, "unsupported_additions", node,
               {"id", "type", "label", "entity_type", "confidence", "rank", "score", "role"}, "node." + str(entity.get("id")))

    ranked = compare_records(audit, "root_causes", rows(use, "root_causes"), rows(attributes, "ranked_root_causes"),
                             {"entity_id": "entity_id", "rank": "rank", "score": "score", "diagnostic_metadata": "diagnostic_metadata"},
                             ("entity_id",), ("entity_id",), "ranked_root_causes", optional=("diagnostic_metadata",))
    for row in rows(attributes, "ranked_root_causes"):
        eid = row.get("entity_id")
        audit.check("derived_representation", "ranked." + str(eid) + ".entity_name", entity_map.get(eid, {}).get("name"), value(row, "entity_name"))
        extras(audit, "unsupported_additions", row,
               {"entity_id", "entity_name", "rank", "score", "diagnostic_metadata"}, "ranked." + str(eid))

    candidate_roles = ("candidate", "root_cause_candidate")
    finding_node_ids = {row.get("entity_id") for row in rows(attributes, "ranked_root_causes")}
    for node in rows(seg, "nodes"):
        node_id = node.get("id")
        audit.check("structure", f"GC7.node[{node_id!r}].candidate_membership",
                    node_id in finding_node_ids, node.get("role") in candidate_roles)

    rels = rows(use, "relationships")
    shared_fields = ("source", "target", "type", "weight", "evidence_ids", "diagnostic_metadata")
    source_mapping = {key: key for key in shared_fields}
    edge_mapping = {**source_mapping, "type": "relationship_type"}
    table_mapping = {**source_mapping, "source": "source_id", "target": "target_id"}
    source_records = relationship_multiset(rels, source_mapping)
    edge_records = relationship_multiset(rows(seg, "edges"), edge_mapping)
    table_records = relationship_multiset(rows(attributes, "relationships"), table_mapping)
    audit.check("structure", "GC6.relationship_multiset", edge_records, table_records)
    for destination, collection, expected_records in (
        ("edges", rows(seg, "edges"), edge_records),
        ("relationships", rows(attributes, "relationships"), table_records),
    ):
        audit.check("relationships", f"P5.{destination}.source_relationship_multiset",
                    source_records, expected_records)
    for i, relationship in enumerate(rels):
        extras(audit, "unmapped_source_fields", relationship, shared_fields,
               f"relationships[{i}].source")

    for destination, collection in (
        ("edges", rows(seg, "edges")),
        ("relationships", rows(attributes, "relationships")),
    ):
        for row in collection:
            if destination == "edges":
                audit.check("derived_representation", "edge.type", "ExplanationRelationship", value(row, "type"))
                allowed = {"source", "target", "type", "relationship_type", "weight", "evidence_ids", "diagnostic_metadata"}
            else:
                for side in ("source", "target"):
                    audit.check("derived_representation", "relationship." + side + "_name",
                                entity_map.get(row.get(side + "_id"), {}).get("name"), value(row, side + "_name"))
                allowed = {"source_id", "target_id", "source_name", "target_name", "type", "weight", "evidence_ids", "diagnostic_metadata"}
            extras(audit, "unsupported_additions", row, allowed, destination)

    for source_key, target_key, mapping, source_id, target_id, defaults, optional in [
        ("events", "timeline_events", {"id": "event_id", "entity_id": "entity_id", "timestamp": "timestamp", "severity": "severity", "label": "label", "evidence_ids": "evidence_ids"}, "id", "event_id", {"severity": 0}, ()),
        ("evidence", "evidence_links", {"id": "evidence_id", "entity_id": "linked_entity", "type": "evidence_type", "timestamp": "timestamp", "title": "title", "content": "content", "details": "details"}, "id", "evidence_id", {}, ("details",))]:
        collection = rows(seg, target_key) if target_key == "evidence_links" else rows(attributes, target_key)
        compare_records(audit, source_key, rows(use, source_key), collection, mapping,
                        (source_id,), (target_id,), target_key, defaults, optional)
        for row in collection:
            eid = row.get("linked_entity" if target_key == "evidence_links" else "entity_id")
            audit.check("derived_representation", target_key + ".entity_name", entity_map.get(eid, {}).get("name"), value(row, "entity_name"))
            allowed = set(mapping.values()) | {"entity_name"}
            if target_key == "evidence_links":
                allowed.add("type")
                audit.check("derived_representation", target_key + ".type", "EvidenceLink", value(row, "type"))
            extras(audit, "unsupported_additions", row, allowed, target_key)
    notes = ["Record order is not diagnostic information; matching uses identifiers and typed relationship endpoints.",
             "Explicitly empty collections are valid. Missing collections and duplicate identifiers fail.",
             "Absent optional metadata/details may be omitted or represented by null; nonnull additions fail.",
             "The result measures preservation under specification 5.0, not RCA accuracy or human diagnostic benefit."]
    return audit.report("USE-to-SEG Transformation Validation", use.get("metadata", {}).get("source_method"),
                        use.get("metadata", {}).get("scenario_name"), {"use": "use.json", "seg": "seg.json"},
                        file_sizes(use_path, seg_path), {"use_to_seg_runtime_seconds": runtime}, notes)
