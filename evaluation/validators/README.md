# Evaluation scripts

See the [reproducibility guide](../../docs/reproducibility.md) for setup, commands, expected results, and report locations. The table describes the scripts used for the manuscript evaluation.

| File | Responsibility |
| --- | --- |
| `freeze_eq2.py` | Verifies the input files listed in the EQ2 case manifest and records the installed implementation hashes. |
| `run_eq2.py` | Runs both EQ2 validation stages for the selected cases and regenerates SEG from the saved USE models. |
| `validate_raw_to_use.py` | Checks each saved USE model against its Raw diagnostic output using the applicable mapping rules. |
| `validate_use_to_seg.py` | Checks the regenerated SEG against its USE input. |
| `verify_evidence_refs.py` | Runs the targeted P6 controls for empty evidence lists and dangling references. |
| `compare_eq3.py` | Compares selected diagnostic lookups across representations. |
| `benchmark_eq3.py` | Checks view equivalence and measures preparation, downstream execution, and total workload time. |
