"""Evidence-reconciled arena timeline.

The review and admission entries share one clock and one page accounting
model.  Four independent records are layered per fixed rank:

* topology physical pages / resident ``base`` model pages;
* host forecasts (``host`` rows, half-open ``[enter, expected_free)``);
* device fence completions (``fence`` rows, exclusive ``completed`` ends);
* independent allocator samples calibrated with the idle probe anchor;
* live outside leases (the separate real-time arena ledger).

Every load number keeps its source label.  The engine never fills a missing
sample or a missing fence/page identity: callers receive the gaps and only
get conclusions the recorded evidence supports.
"""
from ..journal import read_journal, unobserved_runs
from ..memory.foreign import active_leases
from ..storage import integer
from ..telemetry import meters
from ..topology import get_machine, rank_at
from ..topology.eligibility import choice_rows


# Reconciliation outcomes for one (rank, buffer) identity.
MATCHED = 'matched'
DEVICE_EARLIER = 'device_released_earlier'
DEVICE_LATER = 'device_released_later'
HOST_ONLY = 'host_forecast_only'
FENCE_ONLY = 'device_fence_only'


def as_name_list(value):
    """Accept a JSON list or a comma-separated query string."""
    if value is None:
        return None
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str):
        return [item.strip() for item in value.split(',') if item.strip()]
    raise ValueError('expected a window name or a list of window names')


def as_bool(value, default=False):
    """Decode JSON booleans and loopback query strings ('true'/'false')."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ('1', 'true', 'yes', 'on'):
            return True
        if lowered in ('0', 'false', 'no', 'off', ''):
            return False
    return bool(value)


def rank_view(node, rank_name):
    rank = rank_at(node, rank_name)
    return {'rank': rank['rank'], 'pages': rank['pages'], 'base': rank['base'],
            'page_bytes': rank['page_bytes'], 'movable_pages': rank['pages'] - rank['base']}


def reconcile_buffers(host_rows, fence_rows, rank_name):
    """Join host forecasts and device fences on the stable buffer identity."""
    host = {row['buffer']: row for row in host_rows if row['rank'] == rank_name}
    fence = {row['buffer']: row for row in fence_rows if row['rank'] == rank_name}
    items = []
    for name in sorted(set(host) | set(fence)):
        h, f = host.get(name), fence.get(name)
        item = {'rank': rank_name, 'buffer': name,
                'host': None if h is None else {
                    'pages': h['pages'], 'enter': h['enter'], 'expected_free': h['expected_free']},
                'fence': None if f is None else {'completed': f['completed'], 'queue': f['queue']}}
        if h is not None and f is not None:
            delta = f['completed'] - h['expected_free']
            if delta == 0:
                agreement = MATCHED
            elif delta < 0:
                agreement = DEVICE_EARLIER
            else:
                agreement = DEVICE_LATER
            item.update(agreement=agreement, release_tick=f['completed'],
                        release_source='device-fence', discrepancy_ticks=delta)
        elif h is not None:
            item.update(agreement=HOST_ONLY, release_tick=h['expected_free'],
                        release_source='host-forecast', discrepancy_ticks=None)
        else:
            item.update(agreement=FENCE_ONLY, release_tick=f['completed'],
                        release_source='device-fence-only', discrepancy_ticks=None,
                        pages_unknown=True)
        items.append(item)
    return items


def _effective_intervals(reconciled):
    """Page-priced intervals used for capacity, fence-authoritative.

    A fence-only identity has no page count or enter tick, so it cannot be
    priced into the page timeline; it is surfaced as an evidence caveat.
    """
    intervals = []
    unpriced = []
    for item in reconciled:
        h = item['host']
        if h is None:
            unpriced.append({'rank': item['rank'], 'buffer': item['buffer'],
                             'reason': 'fence_without_host_page_record'})
            continue
        intervals.append({'buffer': item['buffer'], 'pages': h['pages'],
                          'enter': h['enter'], 'release': item['release_tick'],
                          'release_source': item['release_source'],
                          'agreement': item['agreement']})
    return intervals, unpriced


def _load_at(intervals, tick):
    return sum(row['pages'] for row in intervals if row['enter'] <= tick < row['release'])


def _lease_intervals(tx, machine, rank_name):
    leases = active_leases(tx, machine, rank_name)
    return [{'lease': row['lease'], 'owner': row['owner'], 'pages': row['pages'],
             'starts': row['starts'], 'ends': row['ends']} for row in leases]


def _lease_load_at(leases, tick):
    return sum(row['pages'] for row in leases if row['starts'] <= tick < row['ends'])


def build_view(tx, request, node, rank, window=None):
    """Assemble every source layer for one request rank and optional window."""
    rank_name = rank['rank']
    view = {'request': request['request'], 'machine': node['machine'], 'rank': rank_view(node, rank_name),
            'host': dict(node['host']), 'window': None,
            'reconciled_buffers': [], 'unpriced_device_buffers': [],
            'meter': None, 'gaps': [], 'tick_evidence': [],
            'buffer_intervals': [], 'forecast_intervals': [], 'leases': []}
    if window is not None:
        view['window'] = {'window': window['window'], 'begin': window['begin'], 'end': window['end']}
        journal = read_journal(tx, window['window'])
        reconciled = reconcile_buffers(journal['host'], journal['fences'], rank_name)
        view['reconciled_buffers'] = reconciled
        intervals, unpriced = _effective_intervals(reconciled)
        view['buffer_intervals'] = intervals
        view['unpriced_device_buffers'] = unpriced
        view['forecast_intervals'] = [
            {'buffer': row['buffer'], 'pages': row['pages'], 'enter': row['enter'],
             'release': row['expected_free']}
            for row in journal['host'] if row['rank'] == rank_name]

        raw = meters.series(tx, {'window': window['window'], 'rank': rank_name})
        anchors = {row['rank']: row for row in raw['anchors']}
        anchor = anchors.get(rank_name)
        samples = sorted((row for row in raw['samples'] if row['rank'] == rank_name),
                         key=lambda row: row['tick'])
        observed = [row['tick'] for row in samples]
        gaps = [{'begin': a, 'end': b}
                for a, b in unobserved_runs(window['begin'], window['end'], observed)]
        view['gaps'] = gaps
        view['meter'] = {'probe': anchor['probe'] if anchor else None,
                         'idle_count': anchor['idle'] if anchor else None,
                         'anchor_present': anchor is not None,
                         'observed_ticks': observed, 'sample_rows': len(samples)}

        by_tick = {row['tick']: row['count'] for row in samples}
        for tick in range(window['begin'], window['end']):
            row = {'tick': tick, 'allocator_observed': tick in by_tick}
            forecast_load = _load_at(view['forecast_intervals'], tick)
            effective_load = _load_at(intervals, tick)
            row['host_forecast_buffer_pages'] = forecast_load
            row['device_effective_buffer_pages'] = effective_load
            if tick in by_tick and anchor is not None:
                calibrated_total = by_tick[tick] - anchor['idle'] + rank['base']
                meter_buffer = calibrated_total - rank['base']
                row['raw_count'] = by_tick[tick]
                row['meter_calibrated_total_pages'] = calibrated_total
                row['meter_buffer_pages'] = meter_buffer
                row['meter_matches_device_reconstruction'] = meter_buffer == effective_load
                row['meter_delta_vs_reconstruction'] = meter_buffer - effective_load
            else:
                row['meter_calibrated_total_pages'] = None
                row['meter_buffer_pages'] = None
                row['meter_matches_device_reconstruction'] = None
                row['meter_delta_vs_reconstruction'] = None
            view['tick_evidence'].append(row)

    view['leases'] = _lease_intervals(tx, node['machine'], rank_name)
    return view


def span_table(view, start, end, include_leases=True):
    """Per-tick page breakdown for the half-open span ``[start, end)``."""
    rank = view['rank']
    rows = []
    for tick in range(start, end):
        window_pages = _load_at(view['buffer_intervals'], tick)
        lease_pages = _lease_load_at(view['leases'], tick) if include_leases else 0
        external = window_pages + lease_pages
        total = rank['base'] + external
        rows.append({'tick': tick, 'resident_base_pages': rank['base'],
                     'window_buffer_pages': window_pages,
                     'live_lease_pages': lease_pages if include_leases else 0,
                     'external_pages': external,
                     'occupied_total_pages': total,
                     'physical_pages': rank['pages'],
                     'movable_free_pages': rank['movable_pages'] - external})
    return rows


def arrangement_shape(request, node, gpu_rows):
    """Validate a split and return its wire/copy duration in ticks."""
    values = len(request['values'])
    gpu_rows = integer(gpu_rows, 'GPU rows', 1, values)
    host_rows = values - gpu_rows
    if host_rows > node['host']['pages']:
        raise Problem('request exceeds host workspace pages')
    copy_bytes = 8 * host_rows
    if copy_bytes > request['max_host_copy']:
        raise Problem('request exceeds host copy allowance')
    rate = node['host']['copy_bytes_per_tick']
    ticks = max(1, (copy_bytes + rate - 1) // rate)
    return {'gpu_rows': gpu_rows, 'host_rows': host_rows, 'copy_bytes': copy_bytes,
            'copy_ticks': ticks, 'ready_at': None}


def check_arrangement(view, arrangement, include_leases=True):
    """Check one concrete start/split against the reconciled physical pages."""
    rank = view['rank']
    start = integer(arrangement['tick'], 'start tick')
    gpu = integer(arrangement['gpu_rows'], 'GPU rows', 1, 128)
    duration = integer(arrangement.get('copy_ticks') or 1, 'run ticks', 1, 4096)
    ready = arrangement.get('ready_at') or start + duration
    table = span_table(view, start, ready, include_leases=include_leases)
    per_tick = []
    fits = True
    peak_total = rank['base'] + gpu
    for row in table:
        total = row['resident_base_pages'] + gpu + row['external_pages']
        item = dict(row)
        item['gpu_workspace_pages'] = gpu
        item['required_total_pages'] = total
        item['fits'] = total <= rank['pages']
        fits = fits and item['fits']
        peak_total = max(peak_total, total)
        per_tick.append(item)
    return {'fits': fits, 'start': start, 'ready_at': ready, 'gpu_rows': gpu,
            'per_tick': per_tick, 'peak_required_total_pages': peak_total,
            'physical_pages': rank['pages'],
            'peak_slack_pages': rank['pages'] - peak_total}


def search_arrangements(request, node, rank, view, include_leases=True):
    """Enumerate every compliant start/split inside the application window.

    Static split legality comes from the same layout table as the empty-arena
    entry; time-dependent physical fit comes from the reconciled timeline.
    Results are ordered by earliest real completion, then least copy cost.
    """
    options = choice_rows(request, node, rank)
    window = view.get('window')
    found = []
    for option in options:
        gpu = option['gpu_rows']
        host_rows = option['host_rows']
        duration = option['service_ticks']
        earliest = request['arrive']
        latest = request['deadline'] - duration
        if window is not None:
            earliest = max(earliest, window['begin'])
            latest = min(latest, window['end'] - duration)
        for start in range(earliest, latest + 1):
            arrangement = {'tick': start, 'gpu_rows': gpu, 'host_rows': host_rows,
                           'copy_bytes': option['copy_bytes'], 'copy_ticks': duration,
                           'ready_at': start + duration}
            check = check_arrangement(view, arrangement, include_leases=include_leases)
            if check['fits']:
                found.append({'tick': start, 'gpu_rows': gpu, 'host_rows': host_rows,
                               'copy_bytes': option['copy_bytes'], 'copy_ticks': duration,
                               'ready_at': start + duration,
                               'peak_required_total_pages': check['peak_required_total_pages'],
                               'peak_slack_pages': check['peak_slack_pages']})
    found.sort(key=lambda item: (item['ready_at'], item['copy_bytes'], -item['gpu_rows'], item['tick']))
    return found


def evidence_limits(view):
    """Human/machine-readable statement of what the evidence does not cover."""
    limits = []
    if view['window'] is None:
        return ['no sealed capture window supplied; only topology and live leases are counted']
    if view['meter'] is None or not view['meter']['anchor_present']:
        limits.append('no independent idle probe anchor for this rank; allocator counts cannot be calibrated')
    if view['gaps']:
        limits.append('allocator samples missing at ' +
                      ', '.join(f'[{g["begin"]},{g["end"]})' for g in view['gaps']) +
                      '; meter corroboration is absent there')
    if view['unpriced_device_buffers']:
        limits.append('fence-only buffers without page records: ' +
                      ', '.join(f'{u["buffer"]}@{u["rank"]}' for u in view['unpriced_device_buffers']))
    mismatches = [item for item in view['reconciled_buffers']
                  if item['agreement'] not in (MATCHED, HOST_ONLY)]
    for item in mismatches:
        limits.append(
            f'{item["rank"]}/{item["buffer"]}: host expected_free={item["host"]["expected_free"] if item["host"] else None} '
            f'but device fence completed={item["fence"]["completed"] if item["fence"] else None}')
    unchecked = [row['tick'] for row in view['tick_evidence']
                 if row['allocator_observed'] and row['meter_matches_device_reconstruction'] is False]
    if unchecked:
        limits.append('meter/reconstruction page mismatch at ticks ' + ','.join(map(str, unchecked)))
    return limits
