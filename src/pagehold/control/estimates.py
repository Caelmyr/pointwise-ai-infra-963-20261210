"""The operator's existing schedule tool uses the host expectation feed."""
from ..journal import read_journal
from ..storage import Problem, integer, object_fields
from ..telemetry import get_capture
from ..topology import get_machine, rank_at, get_request


def context(tx, request_name, window_name):
    request = get_request(tx, request_name)
    capture = get_capture(tx, window_name)
    node = get_machine(tx, request['machine'])
    rank = rank_at(node, request['rank'])
    if capture['machine'] != node['machine']:
        raise Problem('capture and request do not use the same machine')
    return request, capture, node, rank


def expected_live(tx, capture, rank, t):
    data = read_journal(tx, capture['window'])
    rows = [row for row in data['host'] if row['rank'] == rank and row['enter'] <= t < row['expected_free']]
    return {'host_pages': sum(row['pages'] for row in rows),
            'host_buffers': [row['buffer'] for row in rows]}


def needs(request, node, gpu_rows):
    rows = len(request['values'])
    gpu_rows = integer(gpu_rows, 'GPU rows', 1, rows)
    host_rows = rows - gpu_rows
    host_bytes = host_rows*8
    if host_rows > node['host']['pages'] or host_bytes > request['max_host_copy']:
        raise Problem('request exceeds host workspace or copy allowance')
    per_tick = node['host']['copy_bytes_per_tick']
    ticks = max(1, (host_bytes+per_tick-1)//per_tick)
    return {'gpu': gpu_rows, 'host': host_rows, 'host_copy_bytes': host_bytes, 'ticks': ticks}


def quote(tx, request, cap, node, rank, tick, gpu_rows):
    tick = integer(tick, 'launch tick', max(request['arrive'], cap['begin']), cap['end']-1)
    layout = needs(request, node, gpu_rows)
    end = tick+layout['ticks']
    if end > request['deadline'] or end > cap['end']:
        raise Problem('run would leave the dispatch or evidence window')
    largest = {'host_pages': -1, 'host_buffers': []}
    for at in range(tick, end):
        observed = expected_live(tx, cap, rank['rank'], at)
        if observed['host_pages'] > largest['host_pages']:
            largest = observed
    return {'start': tick, 'ready_at': end, 'layout': layout,
            'based_on': 'host-expected-release', **largest,
            'free_gpu': rank['pages'] - rank['base'] - largest['host_pages']}


def inspect(tx, payload):
    object_fields(payload, ('request', 'window', 'tick', 'gpu_rows'))
    return quote(tx, *context(tx, payload['request'], payload['window']), payload['tick'], payload['gpu_rows'])
