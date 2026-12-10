"""A collector submits a finite batch without exposing partial receipt state."""
from ..storage import Problem, fingerprint, key, object_fields
from . import intake, timings

SOURCES = {'host': intake.host, 'fence': intake.fence}


def receive(tx, payload):
    object_fields(payload, ('window', 'report', 'source', 'rows'))
    window = timings.get(tx, payload['window'])['window']
    report = key(payload['report'])
    source = payload['source']
    if not isinstance(source, str) or source not in SOURCES:
        raise Problem('expected a host or fence report')
    rows = payload['rows']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1024:
        raise Problem('collector reports need 1 through 1024 rows')
    item_keys = ('rank', 'buffer', 'pages', 'enter', 'expected_free') if source == 'host' else (
        'rank', 'buffer', 'completed', 'queue')
    material = {}
    for row in rows:
        object_fields(row, item_keys)
        ident = key(row['rank']), key(row['buffer'])
        if ident in material and fingerprint(material[ident]) != fingerprint(row):
            raise Problem(f'conflicting report rows for {ident}')
        material[ident] = row
    content = [material[ident] for ident in sorted(material)]
    receipt = {'window': window, 'report': report, 'source': source, 'count': len(content),
               'body_sha256': fingerprint(content)}
    old = tx.find('collector', window, report)
    if old:
        return tx.put('collector', window, report, receipt)
    timings.mutable(tx, window)
    for row in content:
        SOURCES[source](tx, dict(row, window=window))
    return tx.put('collector', window, report, receipt)


def report_list(tx, payload):
    object_fields(payload, ('window',))
    win = timings.get(tx, payload['window'])
    return {'window': win['window'], 'reports': tx.scan('collector', win['window'])}


def queue_histogram(tx, payload):
    object_fields(payload, ('window',))
    found = intake.read(tx, payload['window'])
    entries = {}
    for item in found['fences']:
        name = item['rank'], item['queue']
        entries.setdefault(name, []).append(item['completed'])
    return {'window': found['window'], 'queues': [
        {'rank': rank, 'queue': queue, 'count': len(ticks), 'first': min(ticks), 'last': max(ticks)}
        for (rank, queue), ticks in sorted(entries.items())]}
