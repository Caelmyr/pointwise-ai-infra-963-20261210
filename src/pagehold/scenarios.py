"""Replay source fixtures and complete a normal request through the consumer."""
import json
from pathlib import Path
from .ops import import_trace, invoke
from .storage import Problem, object_fields

SAMPLE = Path(__file__).resolve().parents[2] / 'sample_data' / 'station.jsonl'


def read_trace(file):
    with Path(file).open(encoding='utf-8') as source:
        for n, row in enumerate(source, 1):
            if not row.strip():
                continue
            try:
                item = object_fields(json.loads(row), ('op', 'body'))
                if not isinstance(item['op'], str):
                    raise Problem('trace row operation must be a string')
                yield item['op'], item['body']
            except (ValueError, TypeError) as error:
                raise Problem(f'trace row {n}: {error}') from error


def handoff(store, request, window, label, tick, gpu_rows):
    plan = invoke(store, 'plan', {'plan': label, 'request': request, 'window': window,
                                 'tick': tick, 'gpu_rows': gpu_rows, 'operator': 'dispatch'})
    execution = invoke(store, 'launch', {'run': label, 'plan': plan['plan'], 'worker': 'worker-a'})
    document = invoke(store, 'publish', {'request': request, 'run': execution['run'], 'delivery': label})
    receipt = invoke(store, 'pull', {'request': request, 'delivery': label, 'consumer': 'frontend',
                                    'at': document['ready_at']})
    ack = invoke(store, 'ack', {'request': request, 'delivery': label, 'consumer': 'frontend',
                                'receipt_sha256': receipt['receipt_sha256'], 'at': receipt['at']})
    return {'plan': plan, 'execution': execution, 'delivery': document, 'receipt': receipt, 'ack': ack}


def demo(store, source=SAMPLE):
    loaded = import_trace(store, read_trace(source))
    handoff_data = handoff(store, 'routine-4', 'obs-a', 'routine-delivery', 4, 4)
    dashboard_a = invoke(store, 'dashboard', {'window': 'obs-a'})
    dashboard_b = invoke(store, 'dashboard', {'window': 'obs-b'})
    metrics = ('complete_ticks', 'pooled', 'rank_peaks', 'rank_end', 'covered_page_ticks')
    return {'source_records': loaded['imported'], 'dashboard': {'a': dashboard_a, 'b': dashboard_b},
            'dashboard_fields_match': all(dashboard_a[m] == dashboard_b[m] for m in metrics), **handoff_data}
