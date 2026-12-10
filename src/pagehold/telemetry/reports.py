"""Review counter coverage and page-unit bounds independently of event timing."""
from ..journal import get_window, unobserved_runs
from ..storage import integer, object_fields
from ..topology import get_machine
from . import meters


def inspect(tx, payload):
    object_fields(payload, ('window',), ('rank',))
    raw = meters.series(tx, payload)
    win = get_window(tx, raw['window'])
    node = get_machine(tx, win['machine'])
    idle = {row['rank']: row for row in raw['anchors']}
    ranks = [payload['rank']] if 'rank' in payload else sorted(node['ranks'])
    per_rank = {rank: [] for rank in ranks}
    for sample in raw['samples']:
        per_rank[sample['rank']].append(sample)
    findings = []
    for name in ranks:
        spec = node['ranks'][name]
        anchor = idle.get(name)
        samples = per_rank[name]
        invalid = []
        if anchor is not None:
            for row in samples:
                occupied = row['count'] - anchor['idle'] + spec['base']
                if not spec['base'] <= occupied <= spec['pages']:
                    invalid.append({'tick': row['tick'], 'corrected_pages': occupied})
        taken = [row['tick'] for row in samples]
        gaps = unobserved_runs(win['begin'], win['end'], taken)
        findings.append({'rank': name, 'idle_probe': anchor['probe'] if anchor else None,
                         'observed_ticks': len(taken), 'gaps': [{'begin': a, 'end': b} for a, b in gaps],
                         'out_of_range': invalid, 'raw_min': min((row['count'] for row in samples), default=None),
                         'raw_max': max((row['count'] for row in samples), default=None)})
    return {'window': raw['window'], 'ranks': findings}


def slice_counts(tx, payload):
    object_fields(payload, ('window', 'rank', 'from', 'until'))
    win = get_window(tx, payload['window'])
    a = integer(payload['from'], 'slice start', win['begin'], win['end']-1)
    b = integer(payload['until'], 'slice end', a+1, win['end'])
    raw = meters.series(tx, {'window': win['window'], 'rank': payload['rank']})
    counts = [x for x in raw['samples'] if a <= x['tick'] < b]
    return {'window': win['window'], 'rank': payload['rank'], 'from': a, 'until': b,
            'counts': counts, 'missing': b-a-len(counts), 'anchors': raw['anchors']}
