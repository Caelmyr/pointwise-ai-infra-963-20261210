"""Static launch feasibility without time-dependent occupancy assumptions."""
from ..storage import integer, object_fields
from . import machine, workorders


def choice_rows(request, node, rank):
    elements = len(request['values'])
    local = rank['pages']-rank['base']
    rented = min(node['host']['pages'], request['max_host_copy']//8, elements-1)
    rows = []
    for host_rows in range(rented+1):
        gpu_rows = elements-host_rows
        if gpu_rows > local:
            continue
        copied = 8 * host_rows
        wire_rate = node['host']['copy_bytes_per_tick']
        elapsed = max(1, (copied+wire_rate-1)//wire_rate)
        if elapsed <= request['deadline'] - request['arrive']:
            rows.append({'gpu_rows': gpu_rows, 'host_rows': host_rows, 'copy_bytes': copied,
                         'service_ticks': elapsed})
    return rows


def show(tx, payload):
    object_fields(payload, ('request',), ('max_choices',))
    request = workorders.get(tx, payload['request'])
    node = machine.get(tx, request['machine'])
    rank = machine.rank_at(node, request['rank'])
    cap = integer(payload.get('max_choices', 128), 'maximum layouts', 1, 128)
    rows = choice_rows(request, node, rank)
    return {'request': request['request'], 'rank': rank['rank'], 'layouts': rows[:cap],
            'total_layouts': len(rows), 'up_to': cap, 'capacity': 'empty-arena'}


def output_envelope(tx, payload):
    object_fields(payload, ('request',))
    request = workorders.get(tx, payload['request'])
    model = request['model']
    ends = [model['gain']*end + model['bias'] for end in (min(request['values']), max(request['values']))]
    by_model = [min(model['clamp_high'], max(model['clamp_low'], end)) for end in ends]
    return {'request': request['request'], 'elements': len(request['values']), 'signed_words': True,
            'output_bytes': 8*len(request['values']), 'smallest_value': min(by_model),
            'largest_value': max(by_model), 'input_sha256': request['input_sha256']}


def layout_bytes(tx, payload):
    object_fields(payload, ('request','gpu_rows'))
    request = workorders.get(tx, payload['request'])
    node = machine.get(tx, request['machine'])
    rank = machine.rank_at(node, request['rank'])
    rows = integer(payload['gpu_rows'], 'GPU rows', 1, len(request['values']))
    host = len(request['values'])-rows
    eligible = any(row['gpu_rows'] == rows for row in choice_rows(request, node, rank))
    return {'request': request['request'], 'gpu_workspace_bytes': rows*rank['page_bytes'],
            'host_workspace_bytes': host*rank['page_bytes'], 'eligible_on_empty_machine': eligible}
