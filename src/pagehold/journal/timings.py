"""One frozen sample interval, shared by independent collectors."""
from ..storage import Problem, integer, key, object_fields
from ..topology import get_machine


def create(tx, payload):
    object_fields(payload, ('window', 'machine', 'begin', 'end'))
    name = key(payload['window'])
    node = get_machine(tx, payload['machine'])
    begin = integer(payload['begin'], 'begin tick')
    end = integer(payload['end'], 'end tick', begin+1)
    if end-begin > 4096:
        raise Problem('collector windows may cover at most 4096 ticks')
    return tx.put('window', '', name,
                  {'window': name, 'machine': node['machine'], 'begin': begin, 'end': end})


def get(tx, name):
    return tx.require('window', '', key(name))


def describe(tx, payload):
    object_fields(payload, ('window',))
    return get(tx, payload['window'])


def mutable(tx, name):
    window = get(tx, name)
    if tx.find('capture', '', name):
        raise Problem(f'capture {name} is frozen')
    return window


def clip(begin, end, window):
    return max(begin, window['begin']), min(end, window['end'])


def overlaps(begin, end, window):
    left, right = clip(begin, end, window)
    return left < right


def ordered_interval(window, begin, end):
    begin = integer(begin, 'allocation tick')
    end = integer(end, 'release tick', begin+1)
    if not overlaps(begin, end, window):
        raise Problem('lifetime does not touch the named capture window')
    return begin, end


def unobserved_runs(left, right, observed):
    """Return missing sampling ranges without assuming the values in them."""
    gaps = []
    cursor = left
    for tick in sorted(set(observed)):
        if not left <= tick < right:
            continue
        if cursor < tick:
            gaps.append((cursor, tick))
        cursor = tick+1
    if cursor < right:
        gaps.append((cursor, right))
    return gaps


def describe_span(tx, payload):
    object_fields(payload, ('window', 'starts', 'ends'))
    frame = get(tx, payload['window'])
    start = integer(payload['starts'], 'span starts')
    stop = integer(payload['ends'], 'span ends', start+1)
    left, right = clip(start, stop, frame)
    width = max(0, right-left)
    return {'window': frame['window'], 'inside_ticks': width, 'outside_ticks': stop-start-width,
            'span_inside': {'starts': left, 'ends': right} if width else None}
