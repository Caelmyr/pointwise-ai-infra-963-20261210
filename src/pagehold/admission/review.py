"""The on-call review entry: rank/time/source/occupancy evidence in one read.

``review`` answers whether several inspection windows support the same
disposition for a fixed-rank request.  It never trusts the pooled dashboard
alone: every window is rebuilt from host forecasts, device fences, the
calibrated allocator meter and (optionally) live leases, with source-level
agreement and coverage gaps shown beside the verdict.
"""
import json

from ..control import estimates
from ..storage import object_fields
from ..telemetry import captures, meters
from ..topology import get_machine, rank_at, get_request
from . import timeline


DASHBOARD_FIELDS = ('complete_ticks', 'pooled', 'rank_peaks', 'rank_end', 'covered_page_ticks')


def _window_names(tx, payload, machine):
    if 'windows' in payload:
        names = timeline.as_name_list(payload['windows'])
    elif 'window' in payload:
        names = [payload['window']]
    else:
        names = [row['window'] for row in tx.scan('capture', '')
                 if row['machine'] == machine['machine']]
        names.sort()
    if not names:
        raise ValueError('no sealed capture windows found for this machine')
    # Order-independent readback: argument and ingestion order must not change
    # the review, mirroring the name-ordered journal scans.
    return sorted(set(names))


def _naive_disposition(tx, request, capture, node, rank, view):
    """The scheduler's default quote: all rows on GPU at the arrival tick."""
    gpu = len(request['values'])
    quote = estimates.quote(tx, request, capture, node, rank, request['arrive'], gpu)
    arrangement = {'tick': quote['start'], 'gpu_rows': quote['layout']['gpu'],
                   'host_rows': quote['layout']['host'], 'copy_bytes': quote['layout']['host_copy_bytes'],
                   'copy_ticks': quote['layout']['ticks'], 'ready_at': quote['ready_at']}
    effective = timeline.check_arrangement(view, arrangement, include_leases=False)
    with_leases = timeline.check_arrangement(view, arrangement, include_leases=True)
    host_allows = quote['layout']['gpu'] <= quote['free_gpu']
    return {
        'shape': {'tick': arrangement['tick'], 'gpu_rows': gpu, 'host_rows': 0,
                  'ready_at': arrangement['ready_at']},
        'host_quote': {'based_on': quote['based_on'], 'free_gpu_pages': quote['free_gpu'],
                       'peak_host_buffer_pages': quote['host_pages'],
                       'buffer_names_at_peak': quote['host_buffers'],
                       'allows': host_allows},
        'device_reconciled_fits': effective['fits'],
        'device_reconciled_check': {
            'peak_required_total_pages': effective['peak_required_total_pages'],
            'physical_pages': effective['physical_pages'],
            'per_tick': effective['per_tick']},
        'with_live_leases_fits': with_leases['fits'],
        'with_live_leases_check': {
            'peak_required_total_pages': with_leases['peak_required_total_pages'],
            'per_tick': with_leases['per_tick']},
        'contradicted_by_device_evidence': host_allows and not effective['fits'],
    }


def _rank_evidence(tx, request, node, window, rank_name):
    """Compact source reconciliation for one rank (used for every attached rank)."""
    view = timeline.build_view(tx, request, node, rank_at(node, rank_name), window)
    tick_rows = view['tick_evidence']
    matched_ticks = [row['tick'] for row in tick_rows
                     if row['allocator_observed'] and row['meter_matches_device_reconstruction'] is True]
    mismatched_ticks = [row['tick'] for row in tick_rows
                       if row['allocator_observed'] and row['meter_matches_device_reconstruction'] is False]
    return {
        'rank': rank_name,
        'pages': view['rank']['pages'], 'base': view['rank']['base'],
        'buffers': [{'buffer': item['buffer'], 'agreement': item['agreement'],
                     'release_tick': item['release_tick'], 'release_source': item['release_source'],
                     'discrepancy_ticks': item['discrepancy_ticks'],
                     'host_pages': item['host']['pages'] if item['host'] else None}
                    for item in view['reconciled_buffers']],
        'sampling_gaps': view['gaps'],
        'meter_corroborated_ticks': matched_ticks,
        'meter_mismatch_ticks': mismatched_ticks,
    }


def _window_report(tx, request, node, rank, name, include_leases):
    capture = captures.get(tx, name)
    window = tx.require('window', '', name)
    if capture['machine'] != node['machine']:
        raise ValueError(f'capture {name} belongs to another machine')
    view = timeline.build_view(tx, request, node, rank, window)
    dashboard = meters.dashboard(tx, {'window': name})
    dashboard_signature = {field: dashboard[field] for field in DASHBOARD_FIELDS}
    arrangements = timeline.search_arrangements(request, node, rank, view,
                                                include_leases=include_leases)
    naive = _naive_disposition(tx, request, capture, node, rank, view)
    all_ranks = sorted(node['ranks'])
    return {
        'window': name,
        'capture_sha256': capture['evidence_sha256'],
        'clock': {'frame_begin': window['begin'], 'frame_end': window['end'],
                  'sample_applies_to': '[tick, tick+1)',
                  'host_expected_free': 'exclusive end', 'fence_completed': 'exclusive end',
                  'lease_ends': 'exclusive end'},
        'rank': view['rank'],
        'request_span': {'arrive': request['arrive'], 'deadline': request['deadline'],
                          'open_ticks': request['deadline'] - request['arrive']},
        'dashboard_signature': dashboard_signature,
        'dashboard_complete_ticks': dashboard['complete_ticks'],
        'sources': capture['sources'],
        'all_rank_evidence': [_rank_evidence(tx, request, node, window, rank_name)
                             for rank_name in all_ranks],
        'reconciliation': {
            'rank': rank['rank'],
            'buffers': view['reconciled_buffers'],
            'tick_occupancy': view['tick_evidence'],
            'sampling_gaps': view['gaps'],
            'unpriced_device_buffers': view['unpriced_device_buffers'],
            'live_leases': view['leases'],
        },
        'evidence_limits': timeline.evidence_limits(view),
        'naive_host_quote_disposition': naive,
        'feasible_arrangements': arrangements,
        'earliest_arrangement': arrangements[0] if arrangements else None,
    }


def _comparison(reports):
    signatures = [tuple(json_canon(report['dashboard_signature'][field]) for field in DASHBOARD_FIELDS)
                  for report in reports]
    dashboard_identical = len(set(signatures)) == 1
    naive_flags = [(r['window'], r['naive_host_quote_disposition']['device_reconciled_fits'])
                   for r in reports]
    same_naive = len({flag for _, flag in naive_flags}) == 1
    shape_sets = []
    for report in reports:
        shape_sets.append({(a['tick'], a['gpu_rows'], a['host_rows'], a['ready_at'], a['copy_bytes'])
                           for a in report['feasible_arrangements']})
    same_arrangement_sets = shape_sets[0] == shape_sets[-1] and all(s == shape_sets[0] for s in shape_sets)
    mismatches = [f"{item['rank']}/{item['buffer']}"
                  for report in reports for item in report['reconciliation']['buffers']
                  if item['agreement'] not in ('matched', 'host_forecast_only')]
    if dashboard_identical and not same_naive:
        code = 'SAME_DASHBOARD_DIFFERENT_DISPOSITION'
        headline = ('两窗看板聚合指标一致，但缓冲身份级来源对不上：相同的宿主报价处置在各窗设备证据下'
                    '可行性不同，不能据相同看板得出同一处置。')
    elif dashboard_identical and same_naive and same_arrangement_sets:
        code = 'SAME_DASHBOARD_SAME_DISPOSITION'
        headline = '两窗看板与逐源证据均支持同一处置。'
    elif not dashboard_identical:
        code = 'DASHBOARD_DIFFERS'
        headline = '两窗看板聚合指标本身不同，仍需逐源核对占用身份与缺口。'
    else:
        code = 'SAME_DASHBOARD_ARRANGEMENT_DIFFERS'
        headline = '看板一致但可行安排集合不同，需按逐时证据选择处置。'
    return {
        'dashboard_metrics_identical': dashboard_identical,
        'compared_metrics': list(DASHBOARD_FIELDS),
        'naive_disposition_by_window': [{'window': w, 'device_reconciled_fits': fits} for w, fits in naive_flags],
        'windows_support_same_naive_disposition': same_naive,
        'feasible_arrangement_sets_equal': same_arrangement_sets,
        'source_mismatch_identities': sorted(set(mismatches)),
        'conclusion_code': code,
        'headline': headline,
        'note': ('看板只汇总完整覆盖 tick 的跨卡页数；它会抵消 rank 之间的逐时再分配，'
                 '也不携带缓冲名与来源口径。处置必须回到 rank、时段、缓冲身份和各来源读数。'),
    }


def json_canon(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def review(tx, payload):
    object_fields(payload, ('request',), ('window', 'windows', 'include_leases'))
    request = get_request(tx, payload['request'])
    node = get_machine(tx, request['machine'])
    rank = rank_at(node, request['rank'])
    names = _window_names(tx, payload, node)
    include_leases = timeline.as_bool(payload.get('include_leases'), False)
    reports = [_window_report(tx, request, node, rank, name, include_leases) for name in names]
    return {'request': request['request'], 'machine': node['machine'], 'rank': rank['rank'],
            'include_live_leases': include_leases, 'windows': reports,
            'comparison': _comparison(reports)}


def capacity_view(tx, payload):
    """Auditable per-tick available workspace with every occupancy layer."""
    object_fields(payload, ('request',), ('window', 'starts', 'ends', 'include_leases', 'tick', 'gpu_rows'))
    request = get_request(tx, payload['request'])
    node = get_machine(tx, request['machine'])
    rank = rank_at(node, request['rank'])
    window = None
    if 'window' in payload:
        window = tx.require('window', '', payload['window'])
        if window['machine'] != node['machine']:
            raise ValueError('window belongs to another machine')
    view = timeline.build_view(tx, request, node, rank, window)
    start = int(payload.get('starts', request['arrive']))
    end = int(payload.get('ends', request['deadline']))
    if end < start:
        raise ValueError('capacity span ends before starts')
    include_leases = timeline.as_bool(payload.get('include_leases'), True)
    table = timeline.span_table(view, start, end, include_leases=include_leases)
    result = {'request': request['request'], 'rank': rank['rank'], 'span': {'starts': start, 'ends': end},
              'include_live_leases': include_leases, 'physical_pages': rank['pages'],
              'resident_base_pages': rank['base'], 'per_tick': table,
              'live_leases': view['leases'], 'window': view['window']}
    if 'tick' in payload and 'gpu_rows' in payload:
        arrangement = {'tick': int(payload['tick']), 'gpu_rows': int(payload['gpu_rows'])}
        shape = timeline.arrangement_shape(request, node, arrangement['gpu_rows'])
        arrangement.update(shape)
        arrangement['ready_at'] = arrangement['tick'] + arrangement['copy_ticks']
        result['check'] = timeline.check_arrangement(view, arrangement, include_leases=include_leases)
        result['arrangement'] = arrangement
    return result
