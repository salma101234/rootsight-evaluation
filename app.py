import sys
from pathlib import Path

import streamlit as st

from pipeline_runner import (
    DEFAULT_NEZHA_EXPORTS,
    PROJECT_ROOT,
    list_nezha_cases,
    read_nezha_case,
    run_pipeline,
)
from visualisation.visual_analytics import render_all_views, render_nezha_evidence
from pipeline_runner import (
    DEFAULT_CAUSELENS_EXPORTS, list_causelens_results, read_causelens_results,
)


def select_nezha_case():
    st.sidebar.header("Nezha exported cases")
    st.sidebar.caption("Load a native case and generate its RootSight explanation.")
    folder = st.sidebar.text_input(
        "Export folder", value=str(DEFAULT_NEZHA_EXPORTS)
    )
    directory = Path(folder).expanduser()
    if not directory.is_absolute():
        directory = PROJECT_ROOT / directory
    directory = directory.resolve()
    cases = list_nezha_cases(directory)
    if not cases:
        st.info(
            "No Nezha case files found. Copy your exported run folder, including "
            "case_0001.json and manifest.json, into data/nezha_exports, "
            "or enter its location in the sidebar."
        )
        return None
    return st.sidebar.selectbox(
        "Native case", options=cases,
        format_func=lambda path: str(path.relative_to(directory)),
    )


def main():
    st.set_page_config(page_title="RootSight Prototype", layout="wide")
    if len(sys.argv) < 2:
        st.error(
            "Please provide an RCA model name. "
            "Example: streamlit run app.py -- coe"
        )
        return
    model_name = sys.argv[1].lower()
    try:
        if model_name == "causelens":
            st.sidebar.header("CauseLens saved results")
            st.sidebar.caption("Loads existing results without executing the model.")
            folder = st.sidebar.text_input("CauseLens export folder", value=str(DEFAULT_CAUSELENS_EXPORTS))
            direct_path = sys.argv[2] if len(sys.argv) > 2 else None
            if direct_path:
                case_path = direct_path
            else:
                files = list_causelens_results(folder)
                if not files:
                    st.info("Place rca_alpha_0.8.json under data/causelens_exports or enter its parent folder.")
                    return
                case_path = st.sidebar.selectbox("CauseLens result file", options=files, format_func=str)
            source, _, results = read_causelens_results(case_path)
            dataset = st.sidebar.text_input("Source dataset", value="aiops_2022")
            default_record = int(sys.argv[3]) if len(sys.argv) > 3 else 1
            if not 1 <= default_record <= len(results["detail"]):
                raise ValueError("CauseLens command record number is outside the available range")
            record = int(st.sidebar.number_input("Native record number", min_value=1,
                max_value=len(results["detail"]), value=default_record, step=1))
            st.caption("CauseLens saved results | record {} of {} | dataset: {}".format(
                record, len(results["detail"]), dataset))
            st.caption("Candidate scores retain their native meaning. Paths are model inferred explanations. "
                       "Observed event timing is unavailable; fault labels are evaluation context.")
            seg_output = run_pipeline(model_name, case_path=source, record_number=record, dataset=dataset)
        elif model_name == "nezha":
            # An optional command argument selects a case directly.
            case_path = sys.argv[2] if len(sys.argv) > 2 else select_nezha_case()
            if case_path is None:
                return
            source, _, case = read_nezha_case(case_path)
            st.caption(
                "Nezha native export | namespace: {} | case: {} | query window: {}".format(
                    case.get("namespace"), case["case_index"],
                    case.get("context", {}).get("abnormal_window_time", "unavailable"),
                )
            )
            seg_output = run_pipeline(model_name, case_path=source)
            render_nezha_evidence(seg_output)
            return
        else:
            seg_output = run_pipeline(model_name)
        render_all_views(seg_output)
    except ValueError as exc:
        st.error(str(exc))
    except Exception as exc:
        st.exception(exc)


if __name__ == "__main__":
    main()
