# RootSight reproducibility guide

Run the commands from the repository root. Install the dependencies declared in the evaluation requirements file. Record the Git revision and Python version for a new run. The reported EQ3 timings came from Windows 11 with Python 3.14.2. Consult the saved benchmark JSON for its environment and trial data.

## Inputs and provenance

The frozen case manifest is `evaluation/validators/eq2-case-manifest.json`. It records the source run identifiers, project relative input paths, SHA-256 hashes, and pilot assignments. Place the 40 Raw and USE inputs at those paths. Run `python -m evaluation.validators.freeze_eq2` and check that it verifies 40 files and reports any implementation or input mismatch. The freeze report goes to `evaluation/evaluation-results/eq2/freeze/`.

## EQ1. Representation coverage

Open `evaluation/evaluation-results/eq1/eq1-coverage-matrix.csv`. Follow the recorded field paths from the Raw export to the USE model for each of the four pilots. The matrix covers diagnostic abstraction, measurement, relationship semantics, and information availability. A source unavailable entry records information absent from the export.

## EQ2. Correctness and semantic preservation

```text
python -m evaluation.validators.run_eq2
```

The runner compares each saved Raw and USE pair, regenerates SEG from USE, and validates that graph. It prints the new results directory under `evaluation/evaluation-results/eq2/`. Save that directory path for EQ3. Its `manifest.json` records input and implementation hashes and per case outcomes. The reported batch is `run-03pn2_1y`, with 20/20 passes at each stage.

| Property | Evidence and verification |
| --- | --- |
| P1 to P3 | Inspect the per case Raw to USE and USE to SEG validation reports for identity and reference, entity type, and rank or position checks. |
| P4 | Open `eq2-p4-score-evidence.csv`. It gives exact source and destination field paths for one scored finding per pilot. Compare numeric values across both stages and score definitions from USE to SEG. The CauseLens Raw record supplies a score without a definition. |
| P5 | Open the [TraceDiag relabelling control folder](../evaluation/evaluation-results/eq2/eq2-p5-relabel-control/). The `control-summary.json` file identifies the pilot, input hashes, and modified fields. Compare the four validation reports to verify that both validators accepted the original pairs and rejected the relabelled copies. |
| P6 | Run the evidence reference controls below. Each pilot should preserve and accept an empty list and reject a dangling reference. The aggregate `control.json` should report PASS. |
| P7 | Open `eq2-p7-timestamp-evidence.csv`. Match events by identifier using the recorded field paths. The reported inspection found 95 explicit null timestamps preserved across five TraceDiag cases. |

Keep the targeted evidence files in `evaluation/evaluation-results/eq2/`. For P6, run this in Windows Command Prompt:

```cmd
for %M in (tracediag slim nezha causelens) do python -m evaluation.validators.verify_evidence_refs --model %M
```

For P5, use the original and modified pairs documented in `control-summary.json`. For T1 call `validate_raw_to_use("tracediag", raw, use, raw_path, use_path, None)` for each pair, keeping Raw fixed. For T2 call `validate_use_to_seg(use, seg, use_path, seg_path, None)` for each pair, keeping the original USE fixed. Import these functions from `evaluation.validators.validate_raw_to_use` and `evaluation.validators.validate_use_to_seg`. The model arguments are parsed JSON objects and the paths are Python `Path` objects. The original pairs should pass. The relabelled pairs should fail relationship matching at each stage. The SEG edge and relationship table row are changed together.

## EQ3. Retrieval and downstream view generation

In Windows Command Prompt, set `EQ2_RUN` to the directory printed by your EQ2 run. The path below is the example for the published batch.

```cmd
set "EQ2_RUN=evaluation\evaluation-results\eq2\run-03pn2_1y"
for %M in (tracediag slim nezha causelens) do python -m evaluation.validators.compare_eq3 --model %M --eq2-run-dir "%EQ2_RUN%"
python -m evaluation.validators.compare_eq3 --model tracediag --neighbourhood-source frontendservice --eq2-run-dir "%EQ2_RUN%"
for %M in (tracediag slim nezha causelens) do python -m evaluation.validators.benchmark_eq3 --model %M --eq2-run-dir "%EQ2_RUN%"
```

The scripts read the pilot Raw and USE files from the manifest and the matching regenerated SEG from the specified EQ2 batch. Reports go to `evaluation/evaluation-results/eq3/<model>/`. Expect four single lookup reports, one TraceDiag neighbourhood report, and four benchmarks. The four lookups should agree with indexed native JSON. The neighbourhood comparison should return the same four outgoing relationships across indexed native JSON, direct USE, and SEG. Each benchmark checks equivalent view data before timing.

Use `preparation_ms` directly and divide `downstream_us` by 1,000 to report milliseconds per request. The reports order the pairs as direct USE, then SEG. Read the measured medians for 1, 10, and 100 requests from `measured_total_ms`. Each trial includes one preparation and all view requests. The published runs observed downstream reductions of 15.57% to 29.35% after preparation. Timing magnitudes and the total time ordering can vary across executions.


### Optional RCAEval setup

The documented EQ2 and EQ3 workflows use the saved inputs included
in this repository. To regenerate the TraceDiag style and SLIM
inspired Raw outputs, obtain the RE2-OB subset from the official
RCAEval project `https://github.com/phamquiluan/RCAEval` and place it at `RCAEval/data/re2-ob/`, with
`RCAEval` next to `rootsight-evaluation`. Run the corresponding
batch script from the RootSight project directory. The scripts list
the five incident directories used in the evaluation.


### Reproduce the NEZHA evidence view

## Reproduce the NEZHA evidence figure

The figure uses the supplied enriched export for NEZHA case 0002
at `data/nezha_exports/enriched_v1_1/case_0002.json`. RootSight
loads the association recorded in this export and displays it
through the linked SEG evidence record.

The enrichment follows the inspected NEZHA evaluation logging
rule. For an expected pattern, the rule selects the first actual
pattern in native return order with the same source template ID.
For pattern `18_78` at native position 4, the selected actual
pattern is `18_191`. Both share source template ID `18`.

From the repository root, run:

```cmd
python -m streamlit run app.py -- nezha "data/nezha_exports/enriched_v1_1/case_0002.json"
```

On the **NEZHA diagnostic patterns and supporting evidence** page,
expand **Pattern 18_78 | Position 4**. Verify that the panel shows
`18_191` as the associated actual pattern, source template `18`
as the basis for the association, and the retained rule under
**Association provenance**.


