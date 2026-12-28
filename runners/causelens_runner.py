"""Load and freeze original CauseLens results; does not execute CauseLens."""
import hashlib
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CAUSELENS_EXPORTS = PROJECT_ROOT / 'data' / 'causelens_exports'


def project_path(path):
    path = Path(path).expanduser()
    return path.resolve() if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def list_causelens_results(exports_directory=None):
    directory = project_path(exports_directory or DEFAULT_CAUSELENS_EXPORTS)
    if not directory.is_dir():
        return []
    return sorted(p.resolve() for p in directory.rglob('rca_alpha_*.json') if p.is_file())


def read_causelens_results(input_path):
    path = project_path(input_path)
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


def run_causelens(input_path, output_path=None, record_number=1, dataset='aiops_2022'):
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
    output = project_path(output_path) if output_path else directory / 'raw.json'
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
