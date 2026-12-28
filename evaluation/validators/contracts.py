"""Declared Raw to USE mapping contracts for RootSight evaluation.

The contract defines the evaluation boundary independently of adapter code.
Native diagnostic and interpretation fields are expected to be preserved in USE.
Source or execution summary fields may be outside USE only when they are explicitly
classified here with a reason. Unknown native fields remain preservation-required.
"""

COMMON_CONTEXT_MAPPINGS = {
    "method": "source_method",
    "scenario": "scenario_name",
}

CONTRACTS = {
    "coe": {
        "records": {
            "links": "causal_chain",
            "spans": None,
            "rules": None,
        },
        "context_mappings": COMMON_CONTEXT_MAPPINGS,
        "non_diagnostic_fields": {},
    },
    "tracediag": {
        "records": {
            "links": "causal_links",
            "spans": "suspicious_spans",
            "rules": None,
        },
        "context_mappings": COMMON_CONTEXT_MAPPINGS,
        "non_diagnostic_fields": {},
    },
    "slim": {
        "records": {
            "links": None,
            "spans": None,
            "rules": "triggered_rules",
        },
        "context_mappings": COMMON_CONTEXT_MAPPINGS,
        "non_diagnostic_fields": {
            "diagnostic_summary": {
                "classification": "source_output_summary",
                "reason": (
                    "Aggregate source/output statistics rather than an additional "
                    "diagnostic finding. The underlying candidates and triggered-rule "
                    "records are validated independently at record and field level."
                ),
            }
        },
    },
}

# This source structure has patterns as candidates and derives pod associations.
# The existing service ranking profile cannot express these mappings.
RAW_MAPPING_PROFILES = {"nezha": "ranked_pattern_export",
                        "causelens": "saved_causal_record"}
