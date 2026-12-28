# RootSight evaluation

RootSight maps heterogeneous microservice root cause analysis outputs to Unified Structured Evidence (USE) and derives a Structured Explanation Graph (SEG). This repository documents the evaluation of representation coverage, diagnostic preservation, and selected downstream operations.

## Repository scope

This repository contains the RootSight code, evaluation scripts, and
supporting materials used to reproduce the experiments reported in the
manuscript. It is a manuscript companion repository. The broader
RootSight project is maintained separately.

## Reproduce the evaluation

1. Use the Git revision associated with the manuscript.
2. Obtain the evaluation inputs listed in `evaluation/validators/eq2-case-manifest.json` and place each file at its recorded `project_path`.
3. From the repository root, install the evaluation dependencies and verify the inputs.

   ```text
   python -m pip install -r requirements.txt
   python -m evaluation.validators.freeze_eq2
   ```

4. Follow the [reproducibility guide](docs/reproducibility.md) for the EQ1 evidence, EQ2 validation, EQ3 retrieval and benchmarks, and the separate NEZHA figure check.

The main workflow starts with saved Raw and USE files for 20 outputs from TraceDiag style, SLIM inspired, NEZHA, and CauseLens. It checks the saved pairs and regenerates SEG. The manifest identifies five cases per implementation and one pilot per implementation.


