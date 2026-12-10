"""Existing host-only workbench for finding candidate manual start ticks."""
from collections import defaultdict, deque
from ..journal import read_journal
from ..storage import integer, object_fields
from . import estimates


def resident_curve(rows, rank, start, stop):
    events = defaultdict(int)
    for row in rows:
        if row['rank'] != rank:
            continue
        a, b = max(start, row['enter']), min(stop, row['expected_free'])
        if a < b:
            events[a] += row['pages']
            events[b] -= row['pages']
    load = 0
    for tick in range(start, stop):
        load += events[tick]
        yield tick, load


def sliding_peak(points, span):
    top = deque()
    start = None
    for tick, load in points:
        if start is None:
            start = tick
        first = tick-span+1
        while top and top[0][0] < first:
            top.popleft()
        while top and top[-1][1] <= load:
            top.pop()
        top.append((tick, load))
        if first >= start:
            yield first, top[0][1]


def windows(tx, payload):
    object_fields(payload, ('request', 'window', 'gpu_rows'), ('limit',))
    req, cap, node, rank = estimates.context(tx, payload['request'], payload['window'])
    layout = estimates.needs(req, node, payload['gpu_rows'])
    limit = integer(payload.get('limit', 64), 'candidate count', 1, 4096)
    a, b = max(req['arrive'], cap['begin']), min(req['deadline'], cap['end'])
    rows = read_journal(tx, cap['window'])['host']
    loads = resident_curve(rows, rank['rank'], a, b)
    spare = rank['pages']-rank['base']-layout['gpu']
    picks = []
    for tick, peak in sliding_peak(loads, layout['ticks']):
        if peak <= spare:
            picks.append({'start': tick, 'finish': tick+layout['ticks'], 'slack_pages': spare-peak})
    return {'request': req['request'], 'window': cap['window'], 'layout': layout,
            'candidates': picks[:limit], 'eligible_ticks': len(picks), 'based_on': 'host-expected-release'}


def idle_spans(tx, payload):
    object_fields(payload, ('request', 'window'))
    req, cap, _, rank = estimates.context(tx, payload['request'], payload['window'])
    rows = read_journal(tx, cap['window'])['host']
    a, b = max(req['arrive'], cap['begin']), min(req['deadline'], cap['end'])
    points = [(a, None), *resident_curve(rows, rank['rank'], a, b), (b, None)]
    prior, spans = None, []
    for t, load in points:
        if load != prior:
            if prior == 0:
                spans.append({'starts': began, 'ends': t})
            began, prior = t, load
    return {'request': req['request'], 'window': cap['window'], 'host_claimed_idle': spans}
