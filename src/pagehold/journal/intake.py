"""Independently ingested host estimates and device fence completions."""
from collections import Counter
from ..storage import Problem, integer, key, object_fields
from ..topology import get_machine, rank_at
from . import timings


def require_new_or_retry(tx, window, family, name, item):
    existing = tx.find(family, window, name)
    if existing is None:
        timings.mutable(tx, window)
    return tx.put(family, window, name, item)


def host(tx, payload):
    object_fields(payload, ('window', 'rank', 'buffer', 'pages', 'enter', 'expected_free'))
    window = timings.get(tx, payload['window'])
    sys = get_machine(tx, window['machine'])
    rank = rank_at(sys, payload['rank'])
    name = key(payload['buffer'])
    n = integer(payload['pages'], 'buffer pages', 1, rank['pages'] - rank['base'])
    enter, end = timings.ordered_interval(window, payload['enter'], payload['expected_free'])
    row = {'buffer': name, 'rank': rank['rank'], 'pages': n, 'enter': enter, 'expected_free': end}
    return require_new_or_retry(tx, window['window'], 'host', f'{rank["rank"]}/{name}', row)


def fence(tx, payload):
    object_fields(payload, ('window', 'rank', 'buffer', 'completed', 'queue'))
    win = timings.get(tx, payload['window'])
    rank = rank_at(get_machine(tx, win['machine']), payload['rank'])
    name = key(payload['buffer'])
    end = integer(payload['completed'], 'fence completion', 1)
    if end <= win['begin']:
        raise Problem('completion cannot predate the capture')
    row = {'buffer': name, 'rank': rank['rank'], 'completed': end, 'queue': key(payload['queue'])}
    return require_new_or_retry(tx, win['window'], 'fence', f'{rank["rank"]}/{name}', row)


def identities(rows):
    return {(row['rank'], row['buffer']) for row in rows}


def counts(rows, tick_field):
    tally = Counter((row['rank'], row[tick_field]) for row in rows)
    return [{'rank': rank, 'tick': tick, 'count': n} for (rank, tick), n in sorted(tally.items())]


def read(tx, window):
    win = timings.get(tx, window)
    return {'window': win['window'], 'host': tx.scan('host', window), 'fences': tx.scan('fence', window)}


def trace(tx, payload):
    object_fields(payload, ('window',))
    return read(tx, payload['window'])


def coverage(tx, payload):
    object_fields(payload, ('window',))
    data = read(tx, payload['window'])
    host_ids, device_ids = identities(data['host']), identities(data['fences'])
    return {'window': data['window'], 'host_times': counts(data['host'], 'expected_free'),
            'completion_times': counts(data['fences'], 'completed'),
            'host_only': sorted(host_ids - device_ids), 'fence_only': sorted(device_ids - host_ids)}
