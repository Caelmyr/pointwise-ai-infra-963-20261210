"""Bounded inference jobs with fixed rank and explicit output contract."""
from ..storage import Problem, fingerprint, integer, key, object_fields
from . import machine


def projection(raw):
    object_fields(raw, ('gain', 'bias', 'clamp_low', 'clamp_high'))
    bounds = ('gain', 'bias', 'clamp_low', 'clamp_high')
    scalars = {name: integer(raw[name], name, -65_536, 65_536) for name in bounds}
    if scalars['clamp_low'] > scalars['clamp_high']:
        raise Problem('projection clamp interval is reversed')
    return scalars


def vector(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 128:
        raise Problem('expected one through 128 scalar features')
    return [integer(value, 'feature', -2**31, 2**31-1) for value in raw]


def create(tx, payload):
    object_fields(payload, ('request', 'machine', 'rank', 'arrive', 'deadline', 'max_host_copy', 'values', 'model'))
    req = key(payload['request'])
    system = machine.get(tx, payload['machine'])
    rank = machine.rank_at(system, payload['rank'])
    features = vector(payload['values'])
    arrive = integer(payload['arrive'], 'arrival tick')
    deadline = integer(payload['deadline'], 'deadline tick', arrive+1)
    max_host_copy = integer(payload['max_host_copy'], 'copy limit in bytes')
    model = projection(payload['model'])
    if deadline - arrive > 4096:
        raise Problem('request must fit within a 4096 tick dispatch budget')
    document = {
        'request': req, 'machine': system['machine'], 'rank': rank['rank'],
        'arrive': arrive, 'deadline': deadline, 'values': features, 'model': model,
        'max_host_copy': max_host_copy,
    }
    document['input_sha256'] = fingerprint({'values': features, 'model': model})
    return tx.put('request', '', req, document)


def get(tx, request):
    return tx.require('request', '', key(request))


def show(tx, payload):
    object_fields(payload, ('request',))
    return get(tx, payload['request'])


def limits(tx, payload):
    object_fields(payload, ('request',))
    request = get(tx, payload['request'])
    system = machine.get(tx, request['machine'])
    rank = machine.rank_at(system, request['rank'])
    count = len(request['values'])
    host_capacity = min(system['host']['pages'], request['max_host_copy']//8)
    return {
        'request': request['request'], 'elements': count, 'rank': rank['rank'],
        'max_gpu_rows': min(count, rank['pages'] - rank['base']),
        'max_host_rows': min(count-1, host_capacity),
        'open_ticks': request['deadline'] - request['arrive'],
    }
