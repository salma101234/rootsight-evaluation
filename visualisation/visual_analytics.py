import json
from pathlib import Path
from typing import List, Optional

import networkx as nx
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# =========================================================
# SEG LOADING
# =========================================================

def load_seg(seg_path):
    seg_path = Path(seg_path)

    if not seg_path.exists():
        st.error(f"SEG file not found: {seg_path}")
        st.stop()

    with seg_path.open("r", encoding="utf-8") as file:
        return json.load(file)


# =========================================================
# VISUAL ANALYTICS
# =========================================================

class VisualAnalyticsLayer:

    @staticmethod
    def render_incident_summary(seg):
        st.subheader("Incident")

        incident = seg.get("incident", {})
        metadata = seg.get("metadata", {})

        st.write(
            f"**ID:** "
            f"{incident.get('incident_id', 'Unknown')}"
        )

        st.write(
            f"**System:** "
            f"{incident.get('system', 'Unknown')}"
        )

        st.write(
            f"**Title:** "
            f"{incident.get('title', 'Unknown')}"
        )

        summary = incident.get("summary")

        if summary:
            st.caption(summary)

        source_method = metadata.get(
            "source_method"
        )

        if source_method:
            st.write(
                f"**RCA Method:** "
                f"{source_method}"
            )


    # =====================================================
    # ROOT CAUSE TABLE
    # =====================================================

    @staticmethod
    def render_root_cause_table(seg):
        st.subheader("Root Causes")

        ranked = (
            seg
            .get("attributes", {})
            .get("ranked_root_causes", [])
        )

        if not ranked:
            st.info(
                "No ranked root cause candidates available."
            )
            return

        dataframe = pd.DataFrame(ranked)

        columns = [
            column
            for column in [
                "entity_name",
                "rank",
                "score"
            ]
            if column in dataframe.columns
        ]

        dataframe = dataframe[columns]

        dataframe = dataframe.rename(
            columns={
                "entity_name": "Service",
                "rank": "Rank",
                "score": "Score"
            }
        )

        st.dataframe(
            dataframe,
            width="stretch",
            hide_index=True
        )


    # =====================================================
    # FAULT PROPAGATION TIMELINE
    # =====================================================

    @staticmethod
    def build_timeline_figure(
        seg,
        selected_entity: Optional[str] = None
    ):

        events = (
            seg
            .get("attributes", {})
            .get("timeline_events", [])
        )

        ranked = (
            seg
            .get("attributes", {})
            .get("ranked_root_causes", [])
        )

        if not events:
            return None

        events_df = pd.DataFrame(events)

        if events_df.empty:
            return None

        events_df["timestamp"] = pd.to_datetime(
            events_df["timestamp"],
            errors="coerce",
            utc=True
        )

        events_df = events_df.dropna(
            subset=["timestamp"]
        )

        if selected_entity and selected_entity != "All":
            events_df = events_df[
                events_df["entity_name"]
                == selected_entity
            ]

        if events_df.empty:
            return None

        events_df = (
            events_df
            .sort_values("timestamp")
            .reset_index(drop=True)
        )

        ranked_df = pd.DataFrame(ranked)

        rank_lookup = {}

        if not ranked_df.empty:

            for _, row in ranked_df.iterrows():
                rank_lookup[
                    row["entity_name"]
                ] = row["rank"]

        events_df["rank"] = (
            events_df["entity_name"]
            .map(rank_lookup)
        )

        service_order = (
            events_df
            .groupby("entity_name")["timestamp"]
            .min()
            .sort_values()
            .index
            .tolist()
        )

        service_to_y = {
            service: index
            for index, service
            in enumerate(service_order)
        }

        events_df["y_pos"] = (
            events_df["entity_name"]
            .map(service_to_y)
        )

        colors = []
        sizes = []

        for _, row in events_df.iterrows():

            rank = row.get("rank")

            if rank == 1:
                colors.append("red")
                sizes.append(18)

            elif (
                pd.notna(rank)
                and rank <= 3
            ):
                colors.append("orange")
                sizes.append(15)

            else:
                colors.append("steelblue")
                sizes.append(12)

        figure = go.Figure()

        figure.add_trace(
            go.Scatter(
                x=events_df["timestamp"],
                y=events_df["y_pos"],

                mode="lines+markers+text",

                text=[
                    str(index + 1)
                    for index
                    in range(len(events_df))
                ],

                textposition="top center",

                customdata=events_df[
                    [
                        "entity_name",
                        "event_id",
                        "label"
                    ]
                ],

                hovertemplate=(
                    "Step: %{text}<br>"
                    "Service: %{customdata[0]}<br>"
                    "Event: %{customdata[1]}<br>"
                    "Details: %{customdata[2]}<br>"
                    "Time: %{x}"
                    "<extra></extra>"
                ),

                marker=dict(
                    size=sizes,
                    color=colors,
                    line=dict(
                        width=1,
                        color="black"
                    )
                ),

                line=dict(
                    width=2,
                    color="gray"
                ),

                name="Propagation path"
            )
        )

        first_event_time = (
            events_df["timestamp"].min()
        )

        if hasattr(
            first_event_time,
            "to_pydatetime"
        ):
            first_event_time = (
                first_event_time.to_pydatetime()
            )

        figure.add_shape(
            type="line",

            x0=first_event_time,
            x1=first_event_time,

            y0=0,
            y1=1,

            xref="x",
            yref="paper",

            line=dict(
                width=2,
                dash="dash",
                color="green"
            )
        )

        figure.add_annotation(
            x=first_event_time,
            y=1,

            xref="x",
            yref="paper",

            text="First observed event",

            showarrow=False,

            yshift=18,

            font=dict(
                color="green"
            )
        )

        root_entity_name = None

        if not ranked_df.empty:

            ranked_df = ranked_df.sort_values(
                by="rank"
            )

            root_entity_name = (
                ranked_df.iloc[0]["entity_name"]
            )

        if root_entity_name:

            root_events = events_df[
                events_df["entity_name"]
                == root_entity_name
            ]

            if not root_events.empty:

                root_time = (
                    root_events.iloc[0][
                        "timestamp"
                    ]
                )

                root_y = (
                    root_events.iloc[0][
                        "y_pos"
                    ]
                )

                if hasattr(
                    root_time,
                    "to_pydatetime"
                ):
                    root_time = (
                        root_time.to_pydatetime()
                    )

                figure.add_annotation(
                    x=root_time,
                    y=root_y,

                    text=(
                        "Rank 1 Root Cause: "
                        f"{root_entity_name}"
                    ),

                    showarrow=False,

                    yshift=36,

                    font=dict(
                        color="red"
                    )
                )

        figure.update_layout(
            height=450,

            margin=dict(
                l=10,
                r=10,
                t=40,
                b=10
            ),

            xaxis_title="Time",
            yaxis_title="Service",

            yaxis=dict(
                tickmode="array",

                tickvals=list(
                    service_to_y.values()
                ),

                ticktext=list(
                    service_to_y.keys()
                )
            ),

            showlegend=False
        )

        return figure


    @staticmethod
    def render_timeline(
        seg,
        selected_entity: Optional[str] = None
    ):

        st.subheader(
            "Fault Propagation Timeline"
        )

        figure = (
            VisualAnalyticsLayer
            .build_timeline_figure(
                seg,
                selected_entity
            )
        )

        if figure is None:
            st.info(
                "No timeline events available "
                "for the current filter."
            )
            return

        st.plotly_chart(
            figure,
            width="stretch"
        )


    # =====================================================
    # CAUSAL GRAPH
    # =====================================================

    @staticmethod
    def render_causal_graph(
        seg,
        selected_entity: Optional[str] = None
    ):

        st.subheader("Causal View")

        edges = seg.get("edges", [])

        if not edges:
            st.info(
                "No causal or service-to-service relationships were provided "
                "by this RCA method. RootSight therefore does not generate "
                "a causal graph for this output."
            )
            return

        graph = nx.DiGraph()

        for node in seg.get(
            "nodes",
            []
        ):

            graph.add_node(
                node["id"],

                name=node.get(
                    "label",
                    node["id"]
                ),

                rank=node.get(
                    "rank"
                ),

                score=node.get(
                    "score"
                ),

                role=node.get(
                    "role"
                )
            )

        for edge in seg.get(
            "edges",
            []
        ):

            graph.add_edge(
                edge["source"],
                edge["target"],

                relationship_type=(
                    edge.get(
                        "relationship_type",
                        "related"
                    )
                ),

                weight=edge.get(
                    "weight",
                    0.0
                ),

                evidence_ids=edge.get(
                    "evidence_ids",
                    []
                )
            )

        if (
            selected_entity
            and selected_entity != "All"
        ):

            selected_node_ids = [
                node_id
                for node_id, attrs
                in graph.nodes(data=True)
                if attrs.get("name")
                == selected_entity
            ]

            if selected_node_ids:

                center = (
                    selected_node_ids[0]
                )

                related_nodes = {
                    center
                }

                related_nodes.update(
                    graph.predecessors(
                        center
                    )
                )

                related_nodes.update(
                    graph.successors(
                        center
                    )
                )

                graph = graph.subgraph(
                    related_nodes
                ).copy()

        if graph.number_of_nodes() == 0:

            st.info(
                "No causal graph available "
                "for the current filter."
            )

            return

        pos = nx.spring_layout(
            graph,
            seed=7
        )

        edge_x: List[float] = []
        edge_y: List[float] = []

        for source, target in graph.edges():

            x0, y0 = pos[source]
            x1, y1 = pos[target]

            edge_x.extend(
                [x0, x1, None]
            )

            edge_y.extend(
                [y0, y1, None]
            )

        edge_trace = go.Scatter(
            x=edge_x,
            y=edge_y,

            mode="lines",

            line=dict(
                width=1.8,
                color="#777"
            ),

            hoverinfo="none",

            name="Dependency"
        )

        node_x = []
        node_y = []

        node_text = []
        node_size = []
        node_color = []
        node_labels = []

        for node_id, attrs in graph.nodes(
            data=True
        ):

            x, y = pos[node_id]

            node_x.append(x)
            node_y.append(y)

            name = attrs.get(
                "name",
                node_id
            )

            rank = attrs.get(
                "rank"
            )

            score = attrs.get(
                "score"
            )

            if rank == 1:

                color = "red"
                size = 48

                label = (
                    f"{name}<br>"
                    "ROOT<br>"
                    "Rank 1"
                )

            elif (
                rank is not None
                and rank <= 3
            ):

                color = "orange"
                size = 38

                label = (
                    f"{name}<br>"
                    f"Rank {rank}"
                )

            elif rank is not None:

                color = "lightblue"
                size = 28

                label = (
                    f"{name}<br>"
                    f"Rank {rank}"
                )

            else:

                color = "lightgray"
                size = 22

                label = name

            node_color.append(color)
            node_size.append(size)
            node_labels.append(label)

            score_text = (
                f"{score:.4f}"
                if isinstance(
                    score,
                    (int, float)
                )
                else "N/A"
            )

            node_text.append(
                f"Service: {name}<br>"
                f"Rank: "
                f"{rank if rank is not None else 'Not ranked'}"
                f"<br>"
                f"Score: {score_text}"
            )

        node_trace = go.Scatter(
            x=node_x,
            y=node_y,

            mode="markers+text",

            text=node_labels,

            textposition="top center",

            hovertext=node_text,

            hoverinfo="text",

            marker=dict(
                size=node_size,
                color=node_color,

                line=dict(
                    width=2,
                    color="black"
                )
            ),

            name="Service"
        )

        figure = go.Figure(
            data=[
                edge_trace,
                node_trace
            ]
        )

        for source, target in graph.edges():

            x0, y0 = pos[source]
            x1, y1 = pos[target]

            figure.add_annotation(
                x=x1,
                y=y1,

                ax=x0,
                ay=y0,

                xref="x",
                yref="y",

                axref="x",
                ayref="y",

                showarrow=True,

                arrowhead=3,

                arrowsize=1,

                arrowwidth=1.6,

                arrowcolor="#555",

                opacity=0.85
            )

        figure.update_layout(
            height=460,

            margin=dict(
                l=10,
                r=10,
                t=10,
                b=10
            ),

            xaxis=dict(
                showgrid=False,
                zeroline=False,
                visible=False
            ),

            yaxis=dict(
                showgrid=False,
                zeroline=False,
                visible=False
            ),

            showlegend=False
        )

        st.plotly_chart(
            figure,
            width="stretch"
        )


    # =====================================================
    # RELATIONSHIP TABLE
    # =====================================================

    @staticmethod
    def render_relationship_table(
        seg,
        selected_entity: Optional[str] = None
    ):

        st.subheader(
            "Relationship Table"
        )

        relationships = (
            seg
            .get("attributes", {})
            .get("relationships", [])
        )

        if not relationships:

            st.info(
                "No relationships available."
            )

            return

        dataframe = pd.DataFrame(
            relationships
        )

        if (
            selected_entity
            and selected_entity != "All"
        ):

            dataframe = dataframe[
                (
                    dataframe["source_name"]
                    == selected_entity
                )
                |
                (
                    dataframe["target_name"]
                    == selected_entity
                )
            ]

        if dataframe.empty:

            st.info(
                "No relationships available "
                "for the current filter."
            )

            return

        columns = [
            column
            for column in [
                "source_name",
                "target_name",
                "type",
                "weight"
            ]
            if column in dataframe.columns
        ]

        dataframe = dataframe[
            columns
        ]

        dataframe = dataframe.rename(
            columns={
                "source_name": "Source",
                "target_name": "Target",
                "type": "Relationship",
                "weight": "Weight"
            }
        )

        st.dataframe(
            dataframe,
            width="stretch",
            hide_index=True
        )


    # =====================================================
    # EVIDENCE PANEL
    # =====================================================

    @staticmethod
    def render_evidence_panel(
        seg,
        selected_entity: Optional[str] = None
    ):

        st.subheader(
            "Evidence Panel"
        )

        evidence_links = seg.get(
            "evidence_links",
            []
        )

        if not evidence_links:

            st.info(
                "No evidence available."
            )

            return

        evidence_df = pd.DataFrame(
            evidence_links
        )

        if (
            selected_entity
            and selected_entity != "All"
        ):

            evidence_df = evidence_df[
                evidence_df["entity_name"]
                == selected_entity
            ]

        if evidence_df.empty:

            st.info(
                "No evidence available "
                "for the current filter."
            )

            return

        for _, row in evidence_df.iterrows():

            entity_name = row.get(
                "entity_name",
                "Unknown"
            )

            evidence_type = row.get(
                "evidence_type",
                "unknown"
            )

            title = row.get(
                "title",
                "Evidence"
            )

            with st.expander(
                f"{entity_name} | "
                f"{evidence_type} | "
                f"{title}"
            ):

                timestamp = row.get(
                    "timestamp"
                )

                if timestamp:
                    st.write(
                        f"**Time:** {timestamp}"
                    )

                st.write(
                    row.get(
                        "content",
                        ""
                    )
                )

                details = row.get("details")

                if isinstance(details, dict) and details:
                    st.markdown("**Diagnostic Details**")

                    detail_rows = []

                    for key, value in details.items():
                        detail_rows.append(
                        {
                            "Field": key.replace("_", " ").title(),
                            "Value": str(value)
                        }
                    )

                    st.dataframe(
                        pd.DataFrame(detail_rows),
                        width="stretch",
                        hide_index=True
                    )


# =========================================================
# COMPLETE ROOTSIGHT VIEW
# =========================================================

def render_all_views(seg_path):

    seg = load_seg(seg_path)

    st.markdown(
        """
        <style>

        .rootsight-alert {
            position: fixed;
            bottom: 25px;
            right: 25px;
            width: 340px;
            background: #c62828;
            color: white;
            border-radius: 12px;
            padding: 18px;
            box-shadow: 0px 6px 18px rgba(0,0,0,.35);
            z-index: 9999;
            font-family: sans-serif;
        }

        .rootsight-alert h4 {
            margin: 0;
            padding: 0;
            color: white;
        }

        .rootsight-alert p {
            margin-top: 10px;
            margin-bottom: 0;
            font-size: 15px;
        }

        .stDeployButton {
            display: none;
        }

        </style>
        """,
        unsafe_allow_html=True
    )

    st.title(
        "RootSight: Structured Visual Explanation of RCA Output"
    )

    st.caption(
        "Transformation of heterogeneous RCA results "
        "into structured and interpretable representations"
    )

    nodes = seg.get(
        "nodes",
        []
    )

    entity_names = [
        node.get(
            "label",
            node["id"]
        )
        for node in nodes
    ]

    ranked = (
        seg
        .get("attributes", {})
        .get("ranked_root_causes", [])
    )

    # =====================================================
    # SIDEBAR
    # =====================================================

    with st.sidebar:

        st.header("Filters")

        selected_entity = st.selectbox(
            "Selected entity",
            ["All"] + entity_names
        )

        st.header(
            "SEG Status"
        )

        validation = (
            seg
            .get("attributes", {})
            .get(
                "validation_report",
                {}
            )
        )

        st.write(
            f"Nodes: "
            f"{len(seg.get('nodes', []))}"
        )

        st.write(
            f"Relationships: "
            f"{len(seg.get('edges', []))}"
        )

        st.write(
            f"Evidence: "
            f"{len(seg.get('evidence_links', []))}"
        )

        st.write(
            f"Timeline Events: "
            f"{len(seg.get('attributes', {}).get('timeline_events', []))}"
        )

        if validation:

            with st.expander(
                "Validation Report"
            ):
                st.json(
                    validation
                )

    # =====================================================
    # TOP SECTION
    # =====================================================

    col1, col2 = st.columns(
        [1, 2]
    )

    with col1:

        VisualAnalyticsLayer.render_incident_summary(
            seg
        )

        VisualAnalyticsLayer.render_root_cause_table(
            seg
        )

    with col2:

        VisualAnalyticsLayer.render_timeline(
            seg,
            selected_entity
        )

    # =====================================================
    # LOWER SECTION
    # =====================================================

    lower_left, lower_right = st.columns(
        [3, 2]
    )

    with lower_left:

        VisualAnalyticsLayer.render_causal_graph(
            seg,
            selected_entity
        )

        VisualAnalyticsLayer.render_relationship_table(
            seg,
            selected_entity
        )

    with lower_right:

        VisualAnalyticsLayer.render_evidence_panel(
            seg,
            selected_entity
        )

    # =====================================================
    # ROOT CAUSE ALERT
    # =====================================================

    if ranked:

        ranked = sorted(
            ranked,
            key=lambda item: (
                item.get("rank")
                if item.get("rank")
                is not None
                else 999
            )
        )

        root = ranked[0]

        root_name = root.get(
            "entity_name",
            root.get(
                "entity_id",
                "Unknown"
            )
        )

        root_rank = root.get(
            "rank"
        )

        root_score = root.get(
            "score"
        )

        score_text = (
            f"{root_score:.4f}"
            if isinstance(
                root_score,
                (int, float)
            )
            else "N/A"
        )

        st.markdown(
            f"""
            <div class="rootsight-alert">

            <details open>

            <summary style="
                cursor:pointer;
                font-size:18px;
                color:white;
            ">
            ⚠ RootSight Alert
            </summary>

            <p style="margin-top:10px;">
            Highest ranked root cause candidate:
            <b>{root_name}</b>
            </p>

            <p>
            Rank: <b>{root_rank}</b><br>
            Score: <b>{score_text}</b>
            </p>

            </details>

            </div>
            """,
            unsafe_allow_html=True
        )

    # =====================================================
    # ARCHITECTURE
    # =====================================================

    st.markdown("---")

    st.subheader(
        "Architecture Mapping"
    )

    st.write(
        "RCA diagnostic output is transformed into "
        "Unified Structured Evidence (USE). "
        "USE is then transformed into the Structured "
        "Explanation Graph (SEG), which provides the "
        "input for the RootSight visual analytics layer."
    )

if __name__ == "__main__":
    render_all_views("outputs/seg/slim_seg.json")
def render_nezha_evidence(seg_path):
    """Render the pattern evidence and association retained in the SEG."""
    seg = load_seg(seg_path)
    records = [
        link["details"]["native_export_pattern"]
        for link in seg.get("evidence_links", [])
        if isinstance(link.get("details"), dict)
        and isinstance(link["details"].get("native_export_pattern"), dict)
    ]

    st.title("NEZHA diagnostic patterns and supporting evidence")
    st.caption(
        "Positions follow the native result list and scores are native pattern scores. "
        "The source supplies no observed event times or service propagation path."
    )

    context = next(
        (link["details"]["native_export_context"]
         for link in seg.get("evidence_links", [])
         if isinstance(link.get("details"), dict)
         and isinstance(link["details"].get("native_export_context"), dict)),
        {},
    )
    with st.expander("Case context and analysis window"):
        incident = seg.get("incident", {})
        if incident.get("system"):
            st.write("System", incident["system"])
        if context:
            st.json(context, expanded=False)
        elif incident:
            st.json(incident, expanded=False)
        else:
            st.info("Case context is unavailable.")

    if not records:
        st.info("No NEZHA pattern evidence is available in this graph.")
        return

    records.sort(key=lambda record: record["position"])
    st.subheader("Pattern overview")
    st.dataframe([
        {"Position": record["position"], "Pattern": record["native"]["events"],
         "Associated pod": record["native"].get("pod") or "Unavailable",
         "Native score": record["native"].get("score"),
         "Resource alert": record["native"].get("resource") or "Unavailable"}
        for record in records
    ], hide_index=True, use_container_width=True)

    def show_pattern(column, label, pattern, descriptions):
        with column:
            st.subheader(label)
            st.code(str(pattern), language=None)
            for endpoint in ("source", "target"):
                st.write(
                    f"{endpoint.title()} template",
                    descriptions.get(f"{endpoint}_template_id", "Unavailable"),
                )
                if descriptions.get(endpoint):
                    st.write(descriptions[endpoint])

    st.subheader("Evidence by pattern")
    for record in records:
        native = record["native"]
        association = record.get("actual_pattern_association") or {}
        actual = association.get("selected_actual_pattern") or {}
        descriptions = record.get("event_descriptions") or {}
        heading = f"Pattern {native['events']} | Position {record['position']}"
        with st.expander(heading):
            st.write("Associated pod", native.get("pod") or "Unavailable")
            st.write("Native pattern score", native.get("score"))
            st.write("Native depth", native.get("deepth"))
            st.write("Resource alert", native.get("resource") or "Unavailable")

            if actual:
                expected_col, actual_col = st.columns(2)
                show_pattern(expected_col, "Expected pattern", native["events"], descriptions)
                actual_descriptions = actual.get("event_descriptions") or {}
                show_pattern(actual_col, "Associated actual pattern", actual["events"],
                             actual_descriptions)
                expected_source = descriptions.get("source_template_id")
                if expected_source is not None and expected_source == actual_descriptions.get("source_template_id"):
                    st.write("Shared source template", expected_source)
            else:
                show_pattern(st.container(), "Native pattern", native["events"], descriptions)
                st.caption("No associated actual pattern is recorded for this finding.")

            if association:
                st.markdown("**Association provenance**")
                if association.get("rule"):
                    st.caption(association["rule"])
                st.json(association, expanded=False)
            st.markdown("**SEG evidence record**")
            st.json(record, expanded=False)
