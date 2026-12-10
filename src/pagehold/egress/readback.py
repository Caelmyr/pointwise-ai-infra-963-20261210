"""A consumer reads a real published payload and keeps an independent receipt."""
from ..storage import Problem, fingerprint, integer, key, object_fields
from . import delivery


def pull(tx, payload):
    object_fields(payload, ('request', 'delivery', 'consumer', 'at'), ('expected_sha256',))
    item = delivery.get(tx, payload['request'], payload['delivery'])
    client = key(payload['consumer'])
    tick = integer(payload['at'], 'consumer read tick')
    if tick < item['ready_at']:
        raise Problem(f'payload is not ready at tick {tick}')
    if 'expected_sha256' in payload and payload['expected_sha256'] != item['payload_sha256']:
        raise Problem('consumer requested a different payload identity')
    path = f'{item["delivery"]}/{client}'
    old = tx.find('receipt', item['request'], path)
    if old:
        return old
    receipt = {'request': item['request'], 'delivery': item['delivery'], 'consumer': client,
               'run': item['run'], 'at': tick, 'ready_at': item['ready_at'], 'values': item['values'],
               'gpu_rows': item['gpu_rows'], 'host_copy_bytes': item['host_copy_bytes'],
               'payload_sha256': item['payload_sha256']}
    receipt['receipt_sha256'] = fingerprint(receipt)
    return tx.put('receipt', item['request'], path, receipt)


def show(tx, payload):
    object_fields(payload, ('request', 'delivery', 'consumer'))
    request, name, client = (key(payload[field]) for field in ('request', 'delivery', 'consumer'))
    return tx.require('receipt', request, f'{name}/{client}')


def verify(tx, payload):
    record = show(tx, payload)
    original = delivery.get(tx, record['request'], record['delivery'])
    witnessed = ('run', 'ready_at', 'values', 'gpu_rows', 'host_copy_bytes', 'payload_sha256')
    if any(record[field] != original[field] for field in witnessed):
        raise Problem('consumer receipt does not match the delivered payload')
    body = {field: value for field, value in record.items() if field != 'receipt_sha256'}
    if fingerprint(body) != record['receipt_sha256']:
        raise Problem('consumer receipt digest is invalid')
    return {'receipt_sha256': record['receipt_sha256'], 'payload_sha256': record['payload_sha256'],
            'consumer': record['consumer'], 'verified_rows': len(record['values'])}


def totals(tx, payload):
    object_fields(payload, ('request',))
    name = key(payload['request'])
    receipts = tx.scan('receipt', name)
    deliveries = {receipt['delivery']: receipt for receipt in receipts}
    return {'request': name, 'consumer_count': len({row['consumer'] for row in receipts}),
            'receipt_count': len(receipts), 'different_deliveries': len(deliveries),
            'delivered_host_copy_bytes': sum(row['host_copy_bytes'] for row in deliveries.values())}
