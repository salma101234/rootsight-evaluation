"""Convert saved CauseLens results into canonical USE. No model execution.

CLI record numbers are one based. Inferred paths are model explanations,
not observed timed propagation. Uses only the Python standard library.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re

ADAPTER_VERSION = '1.1'
EDGE = re.compile(r' --([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)--> ')


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + ' must be a nonempty string')
    return value


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(label + ' must be finite numeric data')
    return value


def _identity(kind, name):
    return 'cl_' + hashlib.sha256((kind + '\0' + name).encode()).hexdigest()


def _parse_path(path):
    parts = EDGE.split(path)
    nodes, weights = [], []
    for i in range(0, len(parts), 2):
        match = re.fullmatch(r'([^:]+): (.+)', parts[i])
        if not match:
            raise ValueError('Unrecognised native path node: ' + parts[i])
        nodes.append((match[1], match[2]))
    for i in range(1, len(parts), 2):
        weights.append((_number(float(parts[i]), 'path weight'), parts[i]))
    return nodes, weights


def build_causelens_use(data, record_number=1, dataset='aiops_2022', scenario_name=None,
                        source_file=None, source_sha256=None):
    """Accept full result object, detail list, or a single native record.

    Preserve unknown native fields in evidence. Invalid path syntax is retained
    with an explicit parsing warning, never silently converted into edges.
    """
    _text(dataset, 'dataset')
    if isinstance(record_number, bool) or not isinstance(record_number, int) or record_number < 1:
        raise ValueError('record_number must be a positive one based integer')
    if isinstance(data, dict) and 'detail' in data:
        records = data['detail']
    elif isinstance(data, list):
        records = data
    elif isinstance(data, dict) and 'cand' in data:
        records = [data]
    else:
        raise ValueError('Expected result.detail, a record list, or one record with cand')
    if not isinstance(records, list) or record_number > len(records):
        raise ValueError('Selected record is outside the available detail list')
    record = records[record_number - 1]
    if not isinstance(record, dict) or not isinstance(record.get('cand'), list):
        raise ValueError('Selected record must contain a cand list')
    # Reject nonfinite numbers anywhere, including preserved extension fields.
    json.dumps(record, allow_nan=False)
    scenario = scenario_name or f'{dataset}_record_{record_number:04d}'
    entities, roots, evidence, relationships = [], [], [], []
    lookup, candidate_keys = {}, set()

    def entity(kind, name):
        key = (kind, name)
        if key not in lookup:
            ident = _identity(kind, name)
            lookup[key] = ident
            entities.append({'id': ident, 'name': name, 'type': kind, 'confidence': None})
        return lookup[key]

    context = entity('analysis_context', scenario)
    evidence.append({'id': 'ev_case_context', 'type': 'evaluation_context',
        'entity_id': context, 'timestamp': None, 'title': 'Native case labels and provenance',
        'content': 'Case context only. Fault labels are not predicted diagnostic evidence.',
        'details': {'native_record_context': deepcopy({k: v for k, v in record.items() if k != 'cand'}),
                    'source_file': source_file, 'source_sha256': source_sha256,
                    'record_number': record_number, 'dataset': dataset,
                    'adapter_version': ADAPTER_VERSION,
                    'timestamp_semantics': 'Native record timestamp; not per-node event timing'}})
    for position, candidate in enumerate(record['cand'], 1):
        if not isinstance(candidate, dict):
            raise ValueError('Each candidate must be an object')
        kind = _text(candidate.get('ntype'), 'candidate.ntype')
        name = _text(candidate.get('name'), 'candidate.name')
        native_id = candidate.get('id')
        if isinstance(native_id, bool) or not isinstance(native_id, int) or native_id < 0:
            raise ValueError('candidate.id must be a nonnegative integer')
        score = _number(candidate.get('score'), 'candidate.score')
        if (kind, native_id) in candidate_keys or (kind, name) in candidate_keys:
            raise ValueError('Duplicate native candidate identity')
        candidate_keys.update([(kind, native_id), (kind, name)])
        ident = entity(kind, name)
        ev = f'ev_candidate_{position:04d}'
        details = {'native_candidate': deepcopy(candidate), 'native_position': position,
                   'path_semantics': 'Model inferred explanation path; weights have native printed precision'}
        path = candidate.get('path')
        if path is not None and not isinstance(path, str):
            raise ValueError('candidate.path must be a string or null')
        if path:
            try:
                nodes, weights = _parse_path(path)
            except ValueError as error:
                details['path_parse_status'] = 'unparsed'
                details['path_parse_warning'] = str(error)
            else:
                details['path_parse_status'] = 'parsed'
                for i, (weight, printed) in enumerate(weights):
                    relationships.append({'source': entity(*nodes[i]), 'target': entity(*nodes[i+1]),
                        'type': 'model_inferred_causal_effect', 'weight': weight, 'evidence_ids': [ev]})
                details['parsed_path_nodes'] = [{'ntype': k, 'name': n} for k, n in nodes]
                details['printed_edge_weights'] = [w[1] for w in weights]
        else:
            details['path_parse_status'] = 'unavailable'
        roots.append({'entity_id': ident, 'rank': position, 'score': score,
                      'diagnostic_metadata': {'native_candidate': deepcopy(candidate),
                                              'native_position': position}})
        evidence.append({'id': ev, 'type': 'native_diagnostic_candidate', 'entity_id': ident,
            'timestamp': None, 'title': f'CauseLens candidate {position}',
            'content': path if path else 'No native explanation path supplied.', 'details': details})
    # One canonical typed edge can be supported by several native paths.
    merged = {}
    for relationship in relationships:
        key = (relationship['source'], relationship['target'], relationship['type'])
        if key not in merged:
            merged[key] = relationship
            continue
        existing = merged[key]
        if existing['weight'] != relationship['weight']:
            raise ValueError('Conflicting native path weights for the same typed edge')
        for evidence_id in relationship['evidence_ids']:
            if evidence_id not in existing['evidence_ids']:
                existing['evidence_ids'].append(evidence_id)
    relationships = list(merged.values())
    return {'metadata': {'schema_version': '1.0', 'source_method': 'CauseLens',
        'implementation_type': 'saved_original_results',
        'generated_at': datetime.now(timezone.utc).isoformat(), 'scenario_name': scenario,
        'input_modality': ['metrics', 'traces'], 'ranking_basis': 'Native candidate list position',
        'score_semantics': {'score_type': 'native_causelens_score', 'display_normalisation': 'none',
                            'cross_method_comparable': False, 'meaning': 'Native score, not probability'},
        'provenance': {'dataset': dataset, 'scenario_id': scenario,
            'notes': 'Saved results only. No CauseLens execution. Native paths and printed weights retained in evidence. No timed events inferred. Source may contain a native top ten candidate limit.'}},
        'incident': {'incident_id': _identity(dataset, scenario), 'system': 'Not specified in native result', 'title': 'CauseLens ' + scenario,
                     'summary': f'{len(roots)} supplied candidates. Native case labels remain in evaluation context.',
                     'start_time': None, 'end_time': None},
        'entities': entities, 'root_causes': roots, 'relationships': relationships,
        'events': [], 'evidence': evidence}


def generate_causelens_use(input_path, output_path, record_number=1,
                           dataset='aiops_2022', scenario_name=None):
    source, destination = Path(input_path), Path(output_path)
    if source.resolve() == destination.resolve():
        raise ValueError('Input and output paths must differ')
    raw = source.read_bytes()
    data = json.loads(raw.decode('utf-8-sig'))
    result = build_causelens_use(data, record_number, dataset, scenario_name,
                                source.name, hashlib.sha256(raw).hexdigest())
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input_path')
    parser.add_argument('output_path')
    parser.add_argument('--record', type=int, default=1, help='One based native record number')
    parser.add_argument('--dataset', default='aiops_2022')
    parser.add_argument('--scenario-name')
    args = parser.parse_args()
    print(generate_causelens_use(args.input_path, args.output_path, args.record,
                                args.dataset, args.scenario_name))


if __name__ == '__main__':
    main()
