"""Freeze source records while letting subsequent scheduler state move forward."""
from ..journal import get_window, read_journal
from ..storage import Problem, fingerprint, key, object_fields
from . import meters


def freeze(tx, payload):
    object_fields(payload, ('window',))
    name = key(payload['window'])
    window = get_window(tx, name)
    trace = read_journal(tx, name)
    counter = meters.series(tx, payload)
    if not (trace['host'] or trace['fences'] or counter['samples']):
        raise Problem('empty collector window cannot be sealed')
    groups = {'host': trace['host'], 'fences': trace['fences'], 'anchors': counter['anchors'],
              'samples': counter['samples']}
    manifest = {'window': name, 'machine': window['machine'], 'begin': window['begin'], 'end': window['end'],
                'sources': {label: {'rows': len(rows), 'sha256': fingerprint(rows)}
                            for label, rows in groups.items()}}
    manifest['evidence_sha256'] = fingerprint(manifest)
    return tx.put('capture', '', name, manifest)


def get(tx, name):
    return tx.require('capture', '', key(name))


def describe(tx, payload):
    object_fields(payload, ('window',))
    return get(tx, payload['window'])


def export(tx, payload):
    object_fields(payload, ('window',))
    cap = get(tx, payload['window'])
    rows = read_journal(tx, cap['window'])
    measurements = meters.series(tx, payload)
    return {'capture': cap, 'host': rows['host'], 'fences': rows['fences'],
            'meters': measurements['samples'], 'anchors': measurements['anchors']}


def compare_sources(tx, payload):
    object_fields(payload, ('left', 'right'))
    a = get(tx, payload['left'])
    b = get(tx, payload['right'])
    if a['machine'] != b['machine'] or a['end']-a['begin'] != b['end']-b['begin']:
        raise Problem('source comparison needs captures from the same machine over equal-width intervals')
    changes = []
    for name, source in sorted(a['sources'].items()):
        other = b['sources'][name]
        changes.append({'source': name, 'left_rows': source['rows'], 'right_rows': other['rows'],
                        'same_raw_records': source['sha256'] == other['sha256']})
    return {'left': a['window'], 'right': b['window'], 'sources': changes}
