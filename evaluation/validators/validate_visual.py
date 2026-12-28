"""Shared visual-preparation validation for all RCA methods.

A timeline is expected only when SEG contains at least one usable native timestamp.
Missing temporal information is a valid heterogeneous-data state: RootSight should
return no timeline rather than inventing timestamps solely for presentation.
"""
from datetime import datetime


def _usable_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        datetime.fromisoformat(text)
        return True
    except ValueError:
        return False


def validate_visual_preparation(seg, figure):
    attributes = seg.get("attributes", {}) if isinstance(seg, dict) else {}
    events = attributes.get("timeline_events", []) if isinstance(attributes, dict) else []
    if not isinstance(events, list):
        events = []

    usable = [event for event in events
              if isinstance(event, dict) and _usable_timestamp(event.get("timestamp"))]
    temporal_data_available = bool(usable)
    figure_created = figure is not None

    if temporal_data_available:
        status = "PASS" if figure_created else "FAIL"
        expected_behavior = "timeline_figure_created"
    else:
        status = "PASS" if not figure_created else "FAIL"
        expected_behavior = "timeline_unavailable_without_inference"

    return {
        "status": status,
        "scope": "Timeline figure construction from the saved SEG only",
        "timeline_events": len(events),
        "events_with_usable_timestamps": len(usable),
        "temporal_data_available": temporal_data_available,
        "timeline_expected": temporal_data_available,
        "figure_created": figure_created,
        "expected_behavior": expected_behavior,
        "policy": (
            "Create a timeline when usable timestamps are available. When temporal "
            "information is unavailable, return no timeline rather than inventing timestamps."
        ),
        "note": "This does not validate the full Streamlit view or browser rendering.",
    }
