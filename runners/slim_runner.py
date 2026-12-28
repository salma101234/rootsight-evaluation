from pathlib import Path
from collections import defaultdict
import json
import math

import numpy as np
import pandas as pd

from utils.config import get_dataset_path


RULE_THRESHOLD = 3.5


def _safe_float(value):
    try:
        value = float(value)
        if np.isnan(value) or np.isinf(value):
            return None
        return value
    except (TypeError, ValueError):
        return None


def _parse_metric_column(column_name):
    """
    Parse RCAEval wide-format metric columns.

    Example:
        checkoutservice_container-cpu-usage-seconds-total

    becomes:
        component = checkoutservice
        metric    = container-cpu-usage-seconds-total
    """
    if "_" not in column_name:
        return None, None

    component, metric = column_name.split("_", 1)
    return component, metric


def _discover_application_candidates(metrics):
    """
    Discover application-level RCA candidates from the metric schema.

    A component is considered an application candidate when its metric
    namespace contains at least one container CPU metric.

    This intentionally excludes infrastructure/node metrics such as:
        gke-..._node-cpu-seconds-total

    and non-service namespaces that do not expose application container
    CPU metrics.

    The candidate set is derived from the telemetry schema; it does not
    use the known scenario label or hard-code checkoutservice.
    """
    component_metrics = defaultdict(list)

    for column in metrics.columns:
        if column == "time":
            continue

        component, metric_name = _parse_metric_column(column)

        if component is None:
            continue

        component_metrics[component].append(metric_name)

    candidates = {
        component
        for component, metric_names in component_metrics.items()
        if any(
            metric_name.startswith("container-cpu-")
            for metric_name in metric_names
        )
    }

    eligible_metric_counts = {
        component: len(component_metrics[component])
        for component in candidates
    }

    return candidates, eligible_metric_counts


def _prepare_metric_series(series, metric_name):
    """
    Prepare one metric series for abnormality analysis.

    Cumulative counters ending in '-total' are converted to first
    differences. Negative differences, which can be caused by counter
    resets, are treated as unavailable.
    """
    values = pd.to_numeric(series, errors="coerce")

    if metric_name.endswith("-total"):
        prepared = values.diff()
        prepared = prepared.where(prepared >= 0)
        return prepared, "counter_delta"

    return values, "raw_value"


def _robust_deviation(series, baseline_size):
    """
    Measure deviation from the initial baseline window.

    Median absolute deviation is used where possible. Standard deviation
    is used only when MAD is zero.
    """
    baseline = series.iloc[:baseline_size].dropna()

    if len(baseline) < 10:
        return None

    median = baseline.median()
    mad = np.median(np.abs(baseline - median))

    if np.isnan(mad):
        return None

    if mad > 0:
        deviation = 0.6745 * (series - median) / mad
        method = "median_absolute_deviation"
    else:
        std = baseline.std()

        if pd.isna(std) or std == 0:
            return None

        deviation = (series - baseline.mean()) / std
        method = "standard_deviation_fallback"

    return {
        "deviation": deviation,
        "baseline_median": median,
        "method": method,
    }


def _bounded_rule_confidence(deviation_score, threshold=RULE_THRESHOLD):
    """
    Convert an unbounded abnormality score into a bounded rule confidence.

    A rule at the trigger threshold starts at confidence 0. Values farther
    above the threshold approach 1 asymptotically.

    This prevents a single very large deviation from dominating the entire
    service ranking.
    """
    if deviation_score < threshold:
        return 0.0

    excess = deviation_score - threshold

    confidence = 1.0 - math.exp(
        -excess / threshold
    )

    return round(confidence, 4)


def _generate_rules(metrics, candidates):
    """
    Generate interpretable SLIM-inspired abnormality rules only for
    application-level candidates.
    """
    rules = []

    baseline_size = max(
        60,
        int(len(metrics) * 0.20)
    )

    for column in metrics.columns:

        if column == "time":
            continue

        component, metric_name = _parse_metric_column(column)

        if component is None or component not in candidates:
            continue

        prepared, value_type = _prepare_metric_series(
            metrics[column],
            metric_name
        )

        result = _robust_deviation(
            prepared,
            baseline_size
        )

        if result is None:
            continue

        deviation = result["deviation"]

        candidate_deviation = (
            deviation.iloc[baseline_size:]
            .dropna()
        )

        if candidate_deviation.empty:
            continue

        absolute_deviation = candidate_deviation.abs()
        max_index = absolute_deviation.idxmax()
        max_deviation = float(
            absolute_deviation.loc[max_index]
        )

        if max_deviation < RULE_THRESHOLD:
            continue

        observed_value = _safe_float(
            prepared.loc[max_index]
        )

        if observed_value is None:
            continue

        signed_deviation = float(
            deviation.loc[max_index]
        )

        direction = (
            "high"
            if signed_deviation > 0
            else "low"
        )

        timestamp = None

        if "time" in metrics.columns:
            raw_time = metrics.loc[
                max_index,
                "time"
            ]

            if not pd.isna(raw_time):
                timestamp = int(raw_time)

        confidence = _bounded_rule_confidence(
            max_deviation
        )

        rule_id = (
            f"rule_{len(rules) + 1:04d}"
        )

        rules.append(
            {
                "rule_id": rule_id,
                "service": component,
                "metric": metric_name,
                "source_column": column,

                "condition": (
                    f"{metric_name} is "
                    f"abnormally {direction}"
                ),

                "direction": direction,

                "observed_value":
                    observed_value,

                "baseline_median":
                    _safe_float(
                        result["baseline_median"]
                    ),

                "deviation_score":
                    round(max_deviation, 4),

                "rule_confidence":
                    confidence,

                "deviation_method":
                    result["method"],

                "metric_value_type":
                    value_type,

                "timestamp":
                    timestamp,

                "rule_source":
                    "SLIM-inspired metric rule",

                "interpretation": (
                    f"{component} triggered an "
                    f"abnormal-{direction} rule "
                    f"for {metric_name}"
                ),
            }
        )

    return rules


def _rank_services(
    rules,
    candidates,
    eligible_metric_counts
):
    """
    Rank application services using bounded rule voting.

    Each triggered rule contributes a confidence in [0, 1].

    To avoid favouring components simply because they expose more metrics,
    the total rule confidence is divided by the number of eligible metrics
    available for that component.

    The resulting raw_localisation_score is therefore a within-scenario
    rule-voting measure, not a probability and not directly comparable
    with CoE or TraceDiag scores.
    """
    service_rules = defaultdict(list)

    for rule in rules:
        service_rules[
            rule["service"]
        ].append(rule)

    rankings = []

    for service in sorted(candidates):

        service_rule_list = (
            service_rules.get(service, [])
        )

        eligible_count = (
            eligible_metric_counts.get(
                service,
                0
            )
        )

        rule_hit_count = len(
            service_rule_list
        )

        confidence_sum = sum(
            rule["rule_confidence"]
            for rule in service_rule_list
        )

        raw_localisation_score = (
            confidence_sum / eligible_count
            if eligible_count > 0
            else 0.0
        )

        rule_hit_rate = (
            rule_hit_count / eligible_count
            if eligible_count > 0
            else 0.0
        )

        mean_rule_confidence = (
            confidence_sum / rule_hit_count
            if rule_hit_count > 0
            else 0.0
        )

        rankings.append(
            {
                "service":
                    service,

                "eligible_metric_count":
                    eligible_count,

                "rule_hit_count":
                    rule_hit_count,

                "rule_hit_rate":
                    round(
                        rule_hit_rate,
                        4
                    ),

                "mean_rule_confidence":
                    round(
                        mean_rule_confidence,
                        4
                    ),

                "raw_localisation_score":
                    round(
                        raw_localisation_score,
                        4
                    ),
            }
        )

    rankings.sort(
        key=lambda item: (
            item[
                "raw_localisation_score"
            ],
            item[
                "rule_hit_count"
            ],
        ),
        reverse=True
    )

    max_score = max(
        (
            item[
                "raw_localisation_score"
            ]
            for item in rankings
        ),
        default=0.0
    )

    for rank, item in enumerate(
        rankings,
        start=1
    ):

        item["rank"] = rank

        item["score"] = (
            round(
                item[
                    "raw_localisation_score"
                ] / max_score,
                4
            )
            if max_score > 0
            else 0.0
        )

        item["score_metadata"] = {
            "source_method":
                "SLIM-inspired",

            "score_type":
                "bounded_rule_voting_localisation_score",

            "raw_score_range":
                "[0, 1]",

            "display_normalisation":
                "within-scenario maximum = 1.0",

            "cross_method_comparable":
                False,
        }

    return rankings


def run_slim(
    output_path="outputs/raw/slim_output.json",
    case_dir=None
):
    """
    Execute a SLIM-inspired interpretable rule-based RCA procedure
    on the selected RCAEval metrics.

    This is NOT the official SLIM implementation.

    Candidate identification is telemetry-derived rather than based on
    the known fault label. Infrastructure node metrics are not treated as
    microservice root-cause candidates.

    Ranking uses bounded rule confidence so that a single extreme metric
    cannot dominate the complete localisation result.
    """
    case_path = Path(
        get_dataset_path() if case_dir is None else case_dir
    ).resolve()

    metrics_path = (
        case_path / "metrics.csv"
    )

    if not metrics_path.exists():
        raise FileNotFoundError(
            f"metrics.csv not found: "
            f"{metrics_path}"
        )

    metrics = pd.read_csv(
        metrics_path
    )

    if "time" not in metrics.columns:
        raise ValueError(
            "RCAEval metrics.csv must "
            "contain a 'time' column."
        )

    candidates, eligible_metric_counts = (
        _discover_application_candidates(
            metrics
        )
    )

    print(
        "Metrics shape:",
        metrics.shape
    )

    print(
        "Application candidates:",
        sorted(candidates)
    )

    print(
        "Generating "
        "SLIM-inspired rules..."
    )

    rules = _generate_rules(
        metrics,
        candidates
    )

    rankings = _rank_services(
        rules,
        candidates,
        eligible_metric_counts
    )

    scenario = (
        case_path.parent.name
        + "/"
        + case_path.name
    )

    output = {
        "method":
            "SLIM-inspired",

        "implementation_type":
            "inspired",

        "scenario":
            scenario,

        "input_modality":
            "metrics",

        "candidate_scope":
            "application components exposing container CPU metrics",

        "candidate_identification":
            (
                "derived from telemetry schema; "
                "no scenario-label-based candidate selection"
            ),

        "ranking_basis":
            (
                "bounded interpretable "
                "metric abnormality rule voting"
            ),

        "score_semantics": {
            "score_type":
                "bounded_rule_voting_localisation_score",

            "meaning":
                (
                    "Triggered-rule confidence is "
                    "bounded to [0,1] and summed "
                    "per component, then divided "
                    "by the number of eligible "
                    "metrics for that component."
                ),

            "display_normalisation":
                "within-scenario maximum = 1.0",

            "cross_method_comparable":
                False,
        },

        "rule_generation": {
            "baseline":
                "first 20% of scenario observations",

            "threshold":
                RULE_THRESHOLD,

            "counter_handling":
                (
                    "metrics ending in '-total' "
                    "are analysed using "
                    "non-negative first differences"
                ),

            "deviation_method":
                (
                    "median absolute deviation "
                    "with standard-deviation fallback"
                ),

            "confidence_mapping":
                (
                    "1 - exp(-(deviation - threshold) / threshold)"
                ),
        },

        "ranked_root_causes":
            rankings,

        "triggered_rules":
            rules,

        "diagnostic_summary": {
            "metric_columns":
                len(metrics.columns) - 1,

            "metric_rows":
                len(metrics),

            "application_candidates":
                len(candidates),

            "services_ranked":
                len(rankings),

            "rules_triggered":
                len(rules),
        },
    }

    output_path = Path(
        output_path
    )

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with open(
        output_path,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            output,
            file,
            indent=2
        )

    print()
    print(
        "SLIM-inspired output saved:",
        output_path
    )

    print(
        "Triggered rules:",
        len(rules)
    )

    print(
        "Ranked services:",
        len(rankings)
    )

    if rankings:
        print()
        print(
            "Top candidates:"
        )

        for item in rankings[:5]:
            print(
                item["rank"],
                item["service"],
                item["score"],
                "raw:",
                item[
                    "raw_localisation_score"
                ],
                "rules:",
                item[
                    "rule_hit_count"
                ],
            )

    return str(
        output_path
    )
