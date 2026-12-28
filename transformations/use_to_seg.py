import json
import re
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd


class ValidationError(Exception):
    """Raised when USE is missing required structure."""


REQUIRED_KEYS = [
    "metadata",
    "incident",
    "entities",
    "root_causes",
    "relationships",
    "events",
    "evidence",
]


def validate_use(use_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate the canonical USE structure and references.
    """

    missing = [
        key
        for key in REQUIRED_KEYS
        if key not in use_data
    ]

    if missing:
        raise ValidationError(
            f"Missing required USE keys: {missing}"
        )

    # Required collections must be lists. Empty lists are valid because
    # some RCA methods genuinely do not provide relationships/events/evidence.
    for key in ["entities", "root_causes", "relationships", "events", "evidence"]:
        if not isinstance(use_data[key], list):
            raise ValidationError(
                f"USE field '{key}' must be a list, got {type(use_data[key]).__name__}"
            )

    entity_ids = {
        entity.get("id")
        for entity in use_data["entities"]
        if isinstance(entity, dict) and entity.get("id")
    }

    issues = []

    # Report malformed/empty identifiers instead of silently inventing values.
    for i, entity in enumerate(use_data["entities"]):
        if not isinstance(entity, dict) or not entity.get("id"):
            issues.append(f"Entity at index {i} has missing/empty id")

    for root_cause in use_data["root_causes"]:
        entity_id = root_cause.get("entity_id")

        if not entity_id:
            issues.append("Root cause has missing/empty entity_id")
        elif entity_id not in entity_ids:
            issues.append(
                "Root cause references unknown entity: "
                f"{entity_id}"
            )

    for relationship in use_data["relationships"]:
        source = relationship.get("source")
        target = relationship.get("target")

        if not source:
            issues.append("Relationship has missing/empty source")
        elif source not in entity_ids:
            issues.append(
                "Relationship references unknown source: "
                f"{source}"
            )

        if not target:
            issues.append("Relationship has missing/empty target")
        elif target not in entity_ids:
            issues.append(
                "Relationship references unknown target: "
                f"{target}"
            )

    for event in use_data["events"]:
        entity_id = event.get("entity_id")

        if not event.get("id"):
            issues.append("Event has missing/empty id")

        if not entity_id:
            issues.append("Event has missing/empty entity_id")
        elif entity_id not in entity_ids:
            issues.append(
                "Event references unknown entity: "
                f"{entity_id}"
            )

        if not event.get("timestamp"):
            issues.append(
                f"Event {event.get('id')} has missing/empty timestamp"
            )

    for evidence in use_data["evidence"]:
        entity_id = evidence.get("entity_id")

        if not evidence.get("id"):
            issues.append("Evidence has missing/empty id")

        if not entity_id:
            issues.append("Evidence has missing/empty entity_id")
        elif entity_id not in entity_ids:
            issues.append(
                "Evidence references unknown entity: "
                f"{entity_id}"
            )

    return {
        "required_keys_present": True,
        "entity_count": len(
            use_data["entities"]
        ),
        "root_cause_count": len(
            use_data["root_causes"]
        ),
        "relationship_count": len(
            use_data["relationships"]
        ),
        "event_count": len(
            use_data["events"]
        ),
        "evidence_count": len(
            use_data["evidence"]
        ),
        "issues": issues,
    }


def build_entity_lookup(
    entities: List[Dict[str, Any]]
) -> Dict[str, Dict[str, Any]]:
    """
    Build entity lookup by entity ID.
    """

    return {
        entity["id"]: entity
        for entity in entities
    }


def build_nodes(
    entities: List[Dict[str, Any]],
    root_causes: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Convert USE entities into SEG ExplanationNodes.

    Root cause rank and score are attached to the
    corresponding explanation node.
    """

    diagnostic_lookup = {
        item["entity_id"]: item
        for item in root_causes
    }

    nodes = []

    for entity in entities:
        entity_id = entity["id"]

        diagnostic = diagnostic_lookup.get(
            entity_id,
            {}
        )

        rank = diagnostic.get("rank")
        score = diagnostic.get("score")
        role = "context"
        if entity_id in diagnostic_lookup:
            role = "root_cause_candidate" if rank == 1 else "candidate"

        node = {
            "id": entity_id,
            "type": "ExplanationNode",
            "label": entity.get(
                "name",
                entity_id
            ),
            "entity_type": entity.get(
                "type",
                "unknown"
            ),
            "confidence": entity.get(
                "confidence"
            ),
            "rank": rank,
            "score": score,
            "role": role,
        }

        nodes.append(node)

    return nodes


def build_edges(
    relationships: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """
    Convert USE relationships into SEG
    ExplanationRelationships.
    """

    edges = []

    for relationship in relationships:

        edges.append({
            "source": relationship["source"],
            "target": relationship["target"],
            "type": "ExplanationRelationship",
            "relationship_type": relationship.get(
                "type",
                "related"
            ),
            "weight": relationship.get("weight"),
            **(
                {"diagnostic_metadata": relationship["diagnostic_metadata"]}
                if "diagnostic_metadata" in relationship else {}
            ),
            "evidence_ids": relationship.get(
                "evidence_ids",
                []
            ),
        })

    return edges


def build_ranked_root_causes(
    root_causes: List[Dict[str, Any]],
    entity_lookup: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Build the ranked root cause representation used
    by RootSight visual analytics.
    """

    rows = []

    for item in root_causes:
        entity_id = item.get("entity_id")

        entity = entity_lookup.get(
            entity_id,
            {}
        )

        rows.append(
            {
                "entity_id": entity_id,
                "entity_name": entity.get("name", entity_id),
                "rank": item.get("rank"),
                "score": item.get("score"),
                "diagnostic_metadata": item.get("diagnostic_metadata"),
            }
        )

    return sorted(
        rows,
        key=lambda item: (
            item.get("rank")
            if item.get("rank") is not None
            else 999,
            -(
                item.get("score")
                if item.get("score") is not None
                else 0
            ),
        ),
    )


def build_timeline_events(
    events: List[Dict[str, Any]],
    entity_lookup: Dict[str, Dict[str, Any]],
    *,
    parse_timestamp=pd.to_datetime,
) -> List[Dict[str, Any]]:
    """
    Prepare USE events for the RootSight
    Fault Propagation Timeline.
    """

    rows = []

    for event in events:
        entity_id = event.get("entity_id")

        entity = entity_lookup.get(
            entity_id,
            {}
        )

        rows.append({
            "event_id": event.get("id"),
            "entity_id": entity_id,
            "entity_name": entity.get(
                "name",
                entity_id
            ),
            "timestamp": event.get("timestamp"),
            "severity": event.get(
                "severity",
                0
            ),
            "label": event.get(
                "label",
                "Event"
            ),
            "evidence_ids": event.get(
                "evidence_ids",
                []
            ),
        })

    # Keep missing timestamps as missing; place them after timestamped events.
    rows.sort(
        key=lambda event: (
            event.get("timestamp") is None or event.get("timestamp") == "",
            parse_timestamp(event.get("timestamp"), errors="coerce")
            if event.get("timestamp") else pd.Timestamp.max
        )
    )

    return rows


def build_evidence_links(
    evidence: List[Dict[str, Any]],
    entity_lookup: Dict[str, Dict[str, Any]],
    *,
    parse_timestamp=pd.to_datetime,
) -> List[Dict[str, Any]]:
    """
    Convert USE evidence into SEG EvidenceLinks.
    """

    evidence_links = []

    for item in evidence:
        entity_id = item.get("entity_id")

        entity = entity_lookup.get(
            entity_id,
            {}
        )

        evidence_links.append(
            {
                "evidence_id": item.get("id"),
                "type": "EvidenceLink",
                "linked_entity": entity_id,
                "entity_name": entity.get("name", entity_id),
                "evidence_type": item.get("type", "unknown"),
                "timestamp": item.get("timestamp"),
                "title": item.get("title", "Untitled"),
                "content": item.get("content", ""),
                "details": item.get("details"),
            }
        )

    # Missing evidence timestamps are preserved as missing rather than invented.
    evidence_links.sort(
        key=lambda item: (
            item.get("timestamp") is None or item.get("timestamp") == "",
            parse_timestamp(item.get("timestamp"), errors="coerce")
            if item.get("timestamp") else pd.Timestamp.max
        )
    )

    return evidence_links


def build_relationship_table(
    relationships: List[Dict[str, Any]],
    entity_lookup: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Prepare relationships for the RootSight
    relationship table.
    """

    rows = []

    for relationship in relationships:

        source_id = relationship["source"]
        target_id = relationship["target"]

        source_entity = entity_lookup.get(
            source_id,
            {}
        )

        target_entity = entity_lookup.get(
            target_id,
            {}
        )

        rows.append({
            "source_id": source_id,
            "source_name": source_entity.get(
                "name",
                source_id
            ),
            "target_id": target_id,
            "target_name": target_entity.get(
                "name",
                target_id
            ),
            "type": relationship.get(
                "type",
                "related"
            ),
            "weight": relationship.get("weight"),
            **(
                {"diagnostic_metadata": relationship["diagnostic_metadata"]}
                if "diagnostic_metadata" in relationship else {}
            ),
            "evidence_ids": relationship.get(
                "evidence_ids",
                []
            ),
        })

    return rows


def build_seg(
    use_data: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Transform canonical USE into the
    Structured Explanation Graph.
    """

    validation_report = validate_use(
        use_data
    )

    entity_lookup = build_entity_lookup(
        use_data["entities"]
    )

    nodes = build_nodes(
        use_data["entities"],
        use_data["root_causes"],
    )

    edges = build_edges(
        use_data["relationships"]
    )

    ranked_root_causes = (
        build_ranked_root_causes(
            use_data["root_causes"],
            entity_lookup,
        )
    )

    utc_timestamps = dict.fromkeys(
        timestamp
        for records in (use_data["events"], use_data["evidence"])
        for record in records
        if isinstance(timestamp := record.get("timestamp"), str)
        and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z",
            timestamp,
        )
        and "1678" <= timestamp[:4] <= "2261"
    )

    parsed = ()
    if utc_timestamps:
        parsed = pd.to_datetime(
            list(utc_timestamps),
            format="%Y-%m-%dT%H:%M:%SZ",
            utc=True,
            errors="coerce",
        )

    timestamp_cache = {
        value: result
        for value, result in zip(utc_timestamps, parsed)
        if not pd.isna(result)
    }

    def parse_timestamp(value, *, errors):
        if not isinstance(value, str):
            return pd.to_datetime(value, errors=errors)
        if value not in timestamp_cache:
            timestamp_cache[value] = pd.to_datetime(value, errors=errors)
        return timestamp_cache[value]

    timeline_events = (
        build_timeline_events(
            use_data["events"],
            entity_lookup,
            parse_timestamp=parse_timestamp,
        )
    )

    evidence_links = (
        build_evidence_links(
            use_data["evidence"],
            entity_lookup,
            parse_timestamp=parse_timestamp,
        )
    )

    relationship_table = (
        build_relationship_table(
            use_data["relationships"],
            entity_lookup,
        )
    )

    seg = {
        "seg_type": (
            "StructuredExplanationGraph"
        ),

        "metadata": use_data[
            "metadata"
        ],

        "incident": use_data[
            "incident"
        ],

        "nodes": nodes,

        "edges": edges,

        "evidence_links": evidence_links,

        "attributes": {
            "ranked_root_causes": (
                ranked_root_causes
            ),
            "timeline_events": (
                timeline_events
            ),
            "relationships": (
                relationship_table
            ),
            "validation_report": (
                validation_report
            ),
        },
    }

    return seg


def generate_seg(
    input_path,
    output_path
):
    """
    Load canonical USE, construct SEG,
    and save the SEG JSON file.
    """

    input_path = Path(
        input_path
    )

    output_path = Path(
        output_path
    )

    with input_path.open(
        "r",
        encoding="utf-8"
    ) as file:
        use_data = json.load(
            file
        )

    seg_data = build_seg(
        use_data
    )

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with output_path.open(
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(
            seg_data,
            file,
            indent=2
        )

    print(
        f"SEG generated: {output_path}"
    )

    return output_path