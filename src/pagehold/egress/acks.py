"""Close the downstream operation only after a named client consumes a result."""
from ..storage import Problem, integer, object_fields, key
from ..topology import get_request
from . import readback


def accept(tx, payload):
    object_fields(payload, ('request', 'delivery', 'consumer', 'at', 'receipt_sha256'))
    request = get_request(tx, payload['request'])
    receipt_ref = {name: payload[name] for name in ('request', 'delivery', 'consumer')}
    proof = readback.verify(tx, receipt_ref)
    receipt = readback.show(tx, receipt_ref)
    if proof['receipt_sha256'] != payload['receipt_sha256']:
        raise Problem('client must acknowledge the receipt it actually read')
    when = integer(payload['at'], 'acknowledgement tick', receipt['at'])
    return tx.put('ack', request['request'], proof['consumer'], {
        'request': request['request'], 'delivery': receipt['delivery'], 'consumer': proof['consumer'],
        'acknowledged_at': when, 'receipt_sha256': proof['receipt_sha256'],
        'result_rows': proof['verified_rows'],
    })


def list_for(tx, payload):
    object_fields(payload, ('request',))
    name = key(payload['request'])
    acks = tx.scan('ack', name)
    pulled = tx.scan('receipt', name)
    remaining = sorted({(x['consumer'], x['delivery']) for x in pulled} -
                       {(x['consumer'], x['delivery']) for x in acks})
    return {'request': name, 'acknowledged': acks,
            'unacknowledged': [{'consumer': consumer, 'delivery': delivery} for consumer, delivery in remaining]}


def get(tx, payload):
    object_fields(payload, ('request', 'consumer'))
    return tx.require('ack', key(payload['request']), key(payload['consumer']))


def service_report(tx, payload):
    object_fields(payload, ('request',))
    request = get_request(tx, payload['request'])
    acknowledgements = tx.scan('ack', request['request'])
    receipts = {(row['delivery'], row['consumer']): row for row in tx.scan('receipt', request['request'])}
    deliveries, clients = set(), []
    for row in acknowledgements:
        proof = receipts.get((row['delivery'], row['consumer']))
        if proof is None or proof['receipt_sha256'] != row['receipt_sha256']:
            raise Problem('acknowledgement is missing the matching consumer proof')
        deliveries.add(row['delivery'])
        clients.append({'consumer': row['consumer'], 'delivery': row['delivery'],
                        'read_latency': proof['at']-request['arrive'],
                        'ready_slack': request['deadline']-proof['ready_at'],
                        'ack_latency': row['acknowledged_at']-proof['at']})
    accounted_bytes = sum(delivery_item['host_copy_bytes'] for delivery_item in tx.scan('delivery', request['request'])
                          if delivery_item['delivery'] in deliveries)
    return {'request': request['request'], 'deadline': request['deadline'], 'clients': clients,
            'total_accepted_transfer': accounted_bytes,
            'first_client_read': min((row['read_latency'] for row in clients), default=None),
            'last_client_read': max((row['read_latency'] for row in clients), default=None),
            'acked_deliveries': sorted(deliveries)}
