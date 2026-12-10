"""Independent reserved-page meter with separately measured idle offsets."""
from ..journal import get_window, require_new_or_retry
from ..storage import Problem, integer, key, object_fields
from ..topology import get_machine, rank_at


def meter_rank(tx, payload):
    win = get_window(tx, payload['window'])
    rank = rank_at(get_machine(tx, win['machine']), payload['rank'])
    return win, rank


def anchor(tx, payload):
    object_fields(payload, ('window', 'rank', 'idle', 'probe'))
    win, rank = meter_rank(tx, payload)
    row = {'rank': rank['rank'], 'idle': integer(payload['idle'], 'idle count', rank['base']),
           'probe': key(payload['probe'])}
    return require_new_or_retry(tx, win['window'], 'anchor', rank['rank'], row)


def observe(tx, payload):
    object_fields(payload, ('window', 'rank', 'tick', 'count'))
    win, rank = meter_rank(tx, payload)
    t = integer(payload['tick'], 'sample tick', win['begin'], win['end']-1)
    row = {'rank': rank['rank'], 'tick': t, 'count': integer(payload['count'], 'page counter')}
    return require_new_or_retry(tx, win['window'], 'sample', f'{rank["rank"]}/{t:07d}', row)


def series(tx, payload):
    object_fields(payload, ('window',), ('rank',))
    win = get_window(tx, payload['window'])
    chosen = payload.get('rank')
    if 'rank' in payload:
        rank_at(get_machine(tx, win['machine']), chosen)
    window = win['window']
    anchors = tx.scan('anchor', window)
    samples = tx.scan('sample', window)
    if chosen is not None:
        anchors = [row for row in anchors if row['rank'] == chosen]
        samples = [row for row in samples if row['rank'] == chosen]
    return {'window': window, 'anchors': anchors, 'samples': samples}


def calibrated(window, node, readings):
    idle = {row['rank']: row['idle'] for row in readings['anchors']}
    total = {t: 0 for t in range(window['begin'], window['end'])}
    counts = {t: 0 for t in total}
    maxima = {}
    ends = {}
    for row in readings['samples']:
        name, tick = row['rank'], row['tick']
        if name not in idle:
            continue
        rank = rank_at(node, name)
        n = row['count'] - idle[name] + rank['base']
        counts[tick] += 1
        total[tick] += n
        maxima[name] = max(maxima.get(name, n), n)
        if tick == window['end']-1:
            ends[name] = n
    return total, counts, maxima, ends


def dashboard(tx, payload):
    object_fields(payload, ('window',))
    win = get_window(tx, payload['window'])
    node = get_machine(tx, win['machine'])
    raw = series(tx, payload)
    total, counts, peak, final = calibrated(win, node, raw)
    full = len(node['ranks'])
    covered = [{'tick': t, 'reserved': total[t]} for t, observed in counts.items() if observed == full]
    return {'window': win['window'], 'complete_ticks': len(covered), 'expected_ticks': len(total),
            'pooled': covered, 'rank_peaks': peak, 'rank_end': final,
            'covered_page_ticks': sum(row['reserved'] for row in covered)}
