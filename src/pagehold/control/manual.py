"""Save reproducible operator-selected start and split."""
from ..storage import Problem, fingerprint, key, object_fields
from . import estimates


def submit(tx, payload):
    object_fields(payload, ('plan', 'request', 'window', 'tick', 'gpu_rows', 'operator'))
    name, by = key(payload['plan']), key(payload['operator'])
    request, cap, node, rank = estimates.context(tx, payload['request'], payload['window'])
    quote = estimates.quote(tx, request, cap, node, rank, payload['tick'], payload['gpu_rows'])
    if quote['layout']['gpu'] > quote['free_gpu']:
        raise Problem('manual estimate has insufficient GPU page headroom')
    plan = {'plan': name, 'request': request['request'], 'rank': rank['rank'], 'machine': node['machine'],
            'window': cap['window'], 'capture_sha256': cap['evidence_sha256'], 'operator': by, 'quote': quote}
    plan['plan_sha256'] = fingerprint(plan)
    return tx.put('plan', '', name, plan)


def get(tx, uid):
    return tx.require('plan', '', key(uid))


def show(tx, payload):
    object_fields(payload, ('plan',))
    return get(tx, payload['plan'])


def list_for(tx, payload):
    object_fields(payload, ('request',))
    request = key(payload['request'])
    return {'request': request, 'plans': [item for item in tx.scan('plan', '') if item['request'] == request]}


def explain(tx, payload):
    object_fields(payload, ('plan',))
    plan = get(tx, payload['plan'])
    quote = plan['quote']
    return {'plan': plan['plan'], 'rank': plan['rank'], 'finish': quote['ready_at'],
            'slack_pages': quote['free_gpu'] - quote['layout']['gpu'],
            'copy_bytes': quote['layout']['host_copy_bytes'],
            'chosen_from': quote['based_on'], 'buffer_names_at_peak': quote['host_buffers']}


def compare(tx, payload):
    object_fields(payload, ('left', 'right'))
    left, right = get(tx, payload['left']), get(tx, payload['right'])
    if left['request'] != right['request'] or left['window'] != right['window']:
        raise Problem('manual plans must refer to the same request and evidence window')
    choices = []
    for item in (left, right):
        quote = item['quote']
        choices.append({'plan': item['plan'], 'ready_at': quote['ready_at'], 'start': quote['start'],
                        'free_gpu': quote['free_gpu'], 'host_copy_bytes': quote['layout']['host_copy_bytes'],
                        'gpu_pages': quote['layout']['gpu']})
    return {'request': left['request'], 'window': left['window'], 'choices': choices}
