import hashlib
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_CAUSELENS_EXPORTS = PROJECT_ROOT / "data" / "causelens_exports"
DEFAULT_NEZHA_EXPORTS = PROJECT_ROOT / "data" / "nezha_exports"


def _project_path(path):
    path = Path(path).expanduser()
    return path.resolve() if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def list_nezha_cases(exports_directory=None):
    """Find saved cases; never execute the native Nezha implementation."""
    directory = _project_path(exports_directory or DEFAULT_NEZHA_EXPORTS)
    if not directory.is_dir():
        return []
    return sorted((p.resolve() for p in directory.rglob("case_*.json") if p.is_file()),
                  key=lambda p: str(p.relative_to(directory)))


def read_nezha_case(case_path):
    path = _project_path(case_path)
    if not path.is_file():
        raise ValueError("Nezha case file not found: " + str(path))
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Cannot read Nezha case JSON: " + str(path)) from exc
    if not isinstance(data, dict) or data.get("export_schema_version") not in ("1.0", "1.1") or not isinstance(data.get("patterns"), list):
        raise ValueError("Select a case JSON from run_nezha_export.py, not manifest.json or a text log.")
    index = data.get("case_index")
    if type(index) is not int or index < 1:
        raise ValueError("Nezha case_index must be a positive integer.")
    return path, raw, data


def _run_nezha_case(case_path):
    from adapters.nezha_to_use import generate_nezha_use

    source, raw_bytes, data = read_nezha_case(case_path)
    digest = hashlib.sha256(raw_bytes).hexdigest()
    case_name = "case_{:04d}".format(data["case_index"])
    # Content-addressed folders prevent different native cases sharing outputs.
    raw_dir = PROJECT_ROOT / "outputs" / "raw" / "nezha" / digest
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_output = raw_dir / (case_name + ".json")
    raw_output.write_bytes(raw_bytes)
    source_manifest = source.parent / "manifest.json"
    manifest_record = None
    if source_manifest.is_file():
        manifest_bytes = source_manifest.read_bytes()
        (raw_dir / "source_manifest.json").write_bytes(manifest_bytes)
        manifest_record = {"copied_from": str(source_manifest),
                           "sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                           "scope": "Unverified companion manifest; native source context, not a RootSight verdict"}
    else:
        # Avoid retaining a companion from an earlier invocation of identical raw bytes.
        previous = raw_dir / "source_manifest.json"
        if previous.exists():
            previous.unlink()
    metadata = {"source_mode": "existing_native_export", "source_case_path": str(source),
                "raw_sha256": digest, "case_index": data["case_index"],
                "namespace": data.get("namespace"), "native_context": data.get("context"),
                "model_execution_seconds": None,
                "native_ranking_call_seconds": data.get("measurements", {}).get("ranking_call_seconds"),
                "source_manifest": manifest_record,
                "scope": "Streamlit case loading and transformation only; no evaluation validation or timing report"}
    (raw_dir / "raw_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    use_output = generate_nezha_use(
        input_path=raw_output,
        output_path=PROJECT_ROOT / "outputs" / "use" / "nezha" / digest / (case_name + "_use.json"),
    )
    return generate_seg(
        input_path=use_output,
        output_path=PROJECT_ROOT / "outputs" / "seg" / "nezha" / digest / (case_name + "_seg.json"),
    )


def list_causelens_results(exports_directory=None):
    directory = _project_path(exports_directory or DEFAULT_CAUSELENS_EXPORTS)
    if not directory.is_dir():
        return []
    return sorted(p.resolve() for p in directory.rglob('rca_alpha_*.json') if p.is_file())


def read_causelens_results(input_path):
    path = _project_path(input_path)
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode('utf-8-sig'))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError('Cannot read CauseLens results: ' + str(path)) from error
    if not isinstance(data, dict) or not isinstance(data.get('detail'), list):
        raise ValueError('Select a CauseLens rca_alpha result with a detail list')
    if not data['detail']:
        raise ValueError('Selected CauseLens results contain no records')
    return path, raw, data


def _freeze_causelens_results(input_path, output_path=None, record_number=1, dataset='aiops_2022'):
    """Return a frozen full native result file, following other runner interfaces.

    record_number identifies the selected record for metadata; the file remains
    unchanged so the adapter can preserve its original position.
    """
    source, raw, data = read_causelens_results(input_path)
    if type(record_number) is not int or not 1 <= record_number <= len(data['detail']):
        raise ValueError('CauseLens record number is outside the available range')
    if not isinstance(dataset, str) or not dataset.strip():
        raise ValueError('Specify the actual CauseLens source dataset')
    digest = hashlib.sha256(raw).hexdigest()
    safe_dataset = hashlib.sha256(dataset.encode()).hexdigest()[:16]
    directory = PROJECT_ROOT / 'outputs' / 'raw' / 'causelens' / safe_dataset / digest
    output = _project_path(output_path) if output_path else directory / 'raw.json'
    if output.resolve() == source.resolve():
        raise ValueError('Source and runner output must differ')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(raw)
    metadata = {'source_mode': 'repository_supplied_saved_results', 'source_path': str(source),
        'raw_sha256': digest, 'dataset': dataset, 'record_number': record_number,
        'record_count': len(data['detail']), 'model_execution_seconds': None,
        'scope': 'Saved output loading only. No model execution, evaluation verdict or timing report.'}
    output.with_name(f'record_{record_number:04d}_metadata.json').write_text(
        json.dumps(metadata, indent=2), encoding='utf-8')
    return output



from transformations.use_to_seg import generate_seg


def run_pipeline(model_name, case_path=None, record_number=1, dataset="aiops_2022"):

    model_name = model_name.lower()

    if model_name == "slim":
        from runners.slim_runner import run_slim
        from adapters.slim_to_use import generate_slim_use
        raw_output = run_slim(output_path="outputs/raw/slim_output.json")
        use_output = generate_slim_use(input_path=raw_output, output_path="outputs/use/slim_use.json")
        return generate_seg(input_path=use_output, output_path="outputs/seg/slim_seg.json")

    if model_name == "causelens":
        from adapters.causelens_to_use import generate_causelens_use
        if case_path is None:
            raise ValueError("Select a saved CauseLens result file before processing.")
        raw_output = _freeze_causelens_results(case_path, record_number=record_number, dataset=dataset)
        digest = hashlib.sha256(Path(raw_output).read_bytes()).hexdigest()
        dataset_key = hashlib.sha256(dataset.encode()).hexdigest()[:16]
        case_name = "record_{:04d}".format(record_number)
        use_output = generate_causelens_use(
            raw_output,
            PROJECT_ROOT / "outputs" / "use" / "causelens" / dataset_key / digest / (case_name + "_use.json"),
            record_number=record_number, dataset=dataset,
            scenario_name=dataset + "_" + digest[:16] + "_" + case_name,
        )
        return generate_seg(
            use_output,
            PROJECT_ROOT / "outputs" / "seg" / "causelens" / dataset_key / digest / (case_name + "_seg.json"),
        )

    if model_name == "nezha":
        if case_path is None:
            raise ValueError("Select an exported Nezha case before processing.")
        return _run_nezha_case(case_path)

    if model_name == "coe":
        from runners.coe_runner import run_coe
        from adapters.coe_to_use import generate_coe_use

        raw_output = run_coe(
            output_path="outputs/raw/coe_output.json"
        )

        use_output = generate_coe_use(
            input_path=raw_output,
            output_path="outputs/use/coe_use.json"
        )

        seg_output = generate_seg(
            input_path=use_output,
            output_path="outputs/seg/coe_seg.json"
        )

        return seg_output
    elif model_name == "tracediag":
        from runners.tracediag_runner import run_tracediag
        from adapters.tracediag_to_use import generate_tracediag_use
    
        raw_output = run_tracediag(
            output_path="outputs/raw/tracediag_output.json"
        )
        #return raw_output

        use_output = generate_tracediag_use(
            input_path=raw_output,
            output_path="outputs/use/tracediag_use.json"
        )

        seg_output = generate_seg(
            input_path=use_output,
            output_path="outputs/seg/tracediag_seg.json"
        )

        return seg_output
    
    

    raise ValueError(
        f"Unsupported RCA model: {model_name}"
    )