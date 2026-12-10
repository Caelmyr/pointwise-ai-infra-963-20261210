"""The live arena journal for leases issued outside inference planning."""
from collections import defaultdict
from ..storage import Problem, integer, key, object_fields
from ..topology import get_machine, rank_at


def add(tx, payload):
    object_fields(payload, ('machine', 'rank', 'lease', 'pages', 'starts', 'ends', 'owner'))
    node = get_machine(tx, payload['machine'])
    rank = rank_at(node, payload['rank'])
    name = key(payload['lease'])
    pages = integer(payload['pages'], 'leased pages', 1, rank['pages']-rank['base'])
    start = integer(payload['starts'], 'lease start')
    end = integer(payload['ends'], 'lease end', start+1)
    row = {'machine': node['machine'], 'rank': rank['rank'], 'lease': name,
           'owner': key(payload['owner']), 'pages': pages, 'starts': start, 'ends': end}
    existing = tx.find('foreign', node['machine'], name)
    if existing is None:
        other = [item for item in active_leases(tx, node['machine'], rank['rank'])
                 if item['starts'] < end and start < item['ends']]
        high = pressure(other + [row], start, end)['peak']
        if high + rank['base'] > rank['pages']:
            raise Problem('outside leases cannot exceed physical GPU pages on their own')
    return tx.put('foreign', node['machine'], name, row)


def close(tx, payload):
    object_fields(payload, ('machine', 'lease', 'owner', 'ends'))
    node = get_machine(tx, payload['machine'])
    item = tx.require('foreign', node['machine'], key(payload['lease']))
    owner = key(payload['owner'])
    if item['owner'] != owner:
        raise Problem('only the lease owner may retire a lease')
    tick = integer(payload['ends'], 'early retirement', item['starts'], item['ends'])
    return tx.put('retired', node['machine'], item['lease'],
                  {'lease': item['lease'], 'ends': tick, 'owner': owner})


def active_leases(tx, name, rank):
    shortened = {item['lease']: item['ends'] for item in tx.scan('retired', name)}
    return [dict(row, ends=shortened.get(row['lease'], row['ends']))
            for row in tx.scan('foreign', name) if row['rank'] == rank
            and row['starts'] < shortened.get(row['lease'], row['ends'])]


def pressure(rows, start, end):
    events = defaultdict(int)
    for row in rows:
        left, right = max(row['starts'], start), min(row['ends'], end)
        if left < right:
            events[left] += row['pages']
            events[right] -= row['pages']
    load, peak = 0, 0
    segments = []
    prev = start
    for tick in sorted(events.keys() | {end}):
        if prev < tick:
            segments.append({'starts': prev, 'ends': tick, 'pages': load})
        load += events[tick]
        peak = max(peak, load)
        prev = tick
    return {'peak': peak, 'segments': segments}


def show(tx, payload):
    object_fields(payload, ('machine', 'rank', 'starts', 'ends'))
    node = get_machine(tx, payload['machine'])
    rank = rank_at(node, payload['rank'])['rank']
    start = integer(payload['starts'], 'range start')
    end = integer(payload['ends'], 'range end', start+1)
    leases = [row for row in active_leases(tx, node['machine'], rank)
              if row['starts'] < end and start < row['ends']]
    return {'machine': node['machine'], 'rank': rank, 'leases': leases, **pressure(leases, start, end)}


def owner_report(tx, payload):
    object_fields(payload, ('machine', 'rank', 'owner', 'starts', 'ends'))
    owner = key(payload['owner'])
    summary = show(tx, {name: value for name, value in payload.items() if name != 'owner'})
    rows = [item for item in summary['leases'] if item['owner'] == owner]
    series = pressure(rows, payload['starts'], payload['ends'])
    return {'owner': owner, 'leases': [row['lease'] for row in rows], 'peak': series['peak'],
            'page_ticks': sum((row['ends']-row['starts'])*row['pages'] for row in series['segments'])}


def seen_at(tx, payload):
    object_fields(payload, ('machine','rank','tick'))
    tick = integer(payload['tick'], 'lease cursor', 0, 999_999)
    lookup = {k: payload[k] for k in ('machine', 'rank')}
    actual = show(tx, dict(lookup, starts=tick, ends=tick+1))
    rank = rank_at(get_machine(tx, actual['machine']), actual['rank'])
    return {'tick': tick, 'rank': rank['rank'], 'static_pages': rank['base'],
            'outside_pages': actual['peak'], 'lease_names': [row['lease'] for row in actual['leases']]}
