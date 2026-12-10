"""Publish a worker output under a stable client-facing delivery key."""
from ..compute import get_run, join, validate_identity, validate_packets
from ..storage import Problem, fingerprint, key, object_fields
from ..topology import get_request


def reconstruct(result, count):
    packets = []
    gpu_rows = 0
    copy_bytes = 0
    for origin, offset, data in validate_packets(result['packets'], count):
        if origin == 'host':
            copy_bytes += len(data)
        else:
            gpu_rows += len(data)//8
        packets.append((offset, data))
    values = join(count, packets)
    if (values != result['values'] or gpu_rows != result['gpu_rows']
            or copy_bytes != result['host_copy_bytes']):
        raise Problem('worker claims do not match the actual packets')
    return values, gpu_rows, copy_bytes


def issue(tx, payload):
    object_fields(payload, ('delivery', 'request', 'run'))
    name = key(payload['delivery'])
    request = get_request(tx, payload['request'])
    result = get_run(tx, payload['run'])
    validate_identity(result)
    if result['request'] != request['request'] or result['input_sha256'] != request['input_sha256']:
        raise Problem('worker output belongs to another request')
    if result['ready_at'] > request['deadline']:
        raise Problem('worker output missed request deadline')
    values, rows, transfer = reconstruct(result, len(request['values']))
    if transfer > request['max_host_copy']:
        raise Problem('worker output spent more than the allowed host transfer')
    delivery = {'delivery': name, 'request': request['request'], 'run': result['run'], 'rank': result['rank'],
                'ready_at': result['ready_at'], 'values': values, 'gpu_rows': rows,
                'host_copy_bytes': transfer, 'result_sha256': result['result_sha256']}
    delivery['payload_sha256'] = fingerprint(delivery)
    return tx.put('delivery', request['request'], name, delivery)


def get(tx, request_id, delivery_id):
    return tx.require('delivery', key(request_id), key(delivery_id))


def show(tx, payload):
    object_fields(payload, ('request', 'delivery'))
    return get(tx, payload['request'], payload['delivery'])


def listing(tx, payload):
    object_fields(payload, ('request',))
    request = get_request(tx, payload['request'])
    return {'request': request['request'], 'deliveries': tx.scan('delivery', request['request'])}
