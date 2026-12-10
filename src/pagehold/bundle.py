"""Move an immutable diagnostic capture to another local workbench."""
from .storage import Problem, canonical, fingerprint, key
from .telemetry import captures
from .topology import machine


def export_records(store, window_name):
    with store.session(write=False) as tx:
        raw = captures.export(tx, {'window': key(window_name)})
        manifest = raw['capture']
        node = machine.get(tx, manifest['machine'])
        specs = ['window', 'machine', 'begin', 'end']
        config = {'machine': node['machine'], 'host': node['host'],
                  'ranks': [node['ranks'][rank] for rank in sorted(node['ranks'])]}
        entries = [('machine', config), ('window', {field: manifest[field] for field in specs})]
        sources = [('host', 'host', 'host'), ('fence', 'fences', 'fences'),
                   ('anchor', 'anchors', 'anchors'), ('sample', 'meters', 'samples')]
        for operation, field, source in sources:
            records = raw[field]
            enrolled = manifest['sources'][source]
            if len(records) != enrolled['rows'] or fingerprint(records) != enrolled['sha256']:
                raise Problem(f'sealed {source} differs from its manifest')
            entries.extend((operation, dict(row, window=manifest['window'])) for row in records)
        entries.append(('seal', {'window': manifest['window']}))
    return entries


def lines(store, window):
    entries = export_records(store, window)
    for action, body in entries:
        yield canonical({'op': action, 'body': body})
