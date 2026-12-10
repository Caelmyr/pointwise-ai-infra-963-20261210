"""Durable review-and-admission decisions and the capacity-gated launch.

An admission record is the wait/acceptance receipt for a fixed-rank request.

* ``admit`` records a decision for a concrete start/split chosen from the
  reconciled evidence.  A fitting arrangement also creates the normal manual
  plan (so the existing launch/publish/pull/ack chain stays the execution
  path); an unfitting one is persisted as ``held`` or ``waiting`` with the
  exact overflow ticks and the still-compliant alternatives.
* ``admission-launch`` starts a plan that was already recorded (for example
  the frozen host-quote plan left before a bypass lease arrived).  It
  re-reads the live arena at launch time and never executes an arrangement
  that exceeds physical pages.
* ``admission`` / ``admissions`` / ``request-status`` let a caller reconnect
  and distinguish a durable wait/deferral from a completed delivery.
"""
from ..compute import execution
from ..control import manual
from ..storage import Problem, integer, key, object_fields
from ..topology import get_machine, rank_at, get_request
from ..journal import get_window
from ..telemetry import captures
from . import timeline


STATUS_ADMITTED = 'admitted'
STATUS_HELD = 'held'
STATUS_WAITING = 'waiting'


def _capacity_summary(check):
    return {'fits': check['fits'], 'start': check['start'], 'ready_at': check['ready_at'],
            'gpu_rows': check['gpu_rows'], 'peak_required_total_pages': check['peak_required_total_pages'],
            'physical_pages': check['physical_pages'], 'peak_slack_pages': check['peak_slack_pages'],
            'per_tick': check['per_tick']}


def _span_capacity(view, request, include_leases=True):
    """Full application-window page table so a hold shows where space is missing."""
    return timeline.span_table(view, request['arrive'], request['deadline'],
                               include_leases=include_leases)


def _blocked_reason(check, alternatives):
    overflows = [{'tick': row['tick'], 'required_total_pages': row['required_total_pages'],
                  'physical_pages': row['physical_pages'],
                  'window_buffer_pages': row['window_buffer_pages'],
                  'live_lease_pages': row['live_lease_pages'],
                  'resident_base_pages': row['resident_base_pages'],
                  'gpu_workspace_pages': row['gpu_workspace_pages']}
                 for row in check['per_tick'] if not row['fits']]
    if not alternatives:
        code = 'NO_LAUNCHABLE_ARRANGEMENT'
        message = ('申请期限内没有任何满足截止时刻、物理页上限与宿主复制预算的安排；'
                   '已持久化为等待/暂缓结果，需等待占用释放或调整申请。')
        status = STATUS_WAITING
    else:
        code = 'REQUESTED_ARRANGEMENT_OVER_CAPACITY'
        message = ('指定安排在生效时段超过该 rank 的物理页；同期限内仍有合规安排可选，'
                   '原计划暂缓，未产生运行或交付。')
        status = STATUS_HELD
    return {'reason_code': code, 'message': message, 'overflow_ticks': overflows,
            'alternatives_count': len(alternatives),
            'earliest_feasible': alternatives[0] if alternatives else None}, status


def _base_document(admission, request, node, rank, window_name, operator, kind):
    return {'admission': admission, 'request': request['request'], 'machine': node['machine'],
            'rank': rank['rank'], 'window': window_name, 'operator': operator,
            'entry': kind, 'status': STATUS_WAITING, 'arrangement': None, 'plan': None,
            'run': None, 'capacity': None, 'blocked': None, 'alternatives': [],
            'evidence_limits': []}


def _persist_decision(tx, doc):
    return tx.put('admission', doc['request'], doc['admission'], doc)


def admit(tx, payload):
    object_fields(payload, ('admission', 'request', 'window', 'tick', 'gpu_rows', 'operator'),
                  ('plan', 'worker', 'run', 'note'))
    admission_id = key(payload['admission'])
    operator = key(payload['operator'])
    request = get_request(tx, payload['request'])
    node = get_machine(tx, request['machine'])
    rank = rank_at(node, request['rank'])
    window = get_window(tx, payload['window'])
    if window['machine'] != node['machine']:
        raise Problem('admission window and request use different machines')
    try:
        capture = captures.get(tx, window['window'])
        capture_sha = capture['evidence_sha256']
    except Problem:
        capture_sha = None

    shape = timeline.arrangement_shape(request, node, payload['gpu_rows'])
    start = integer(payload['tick'], 'admission tick',
                    max(request['arrive'], window['begin']), window['end'] - 1)
    arrangement = {'tick': start, **shape, 'ready_at': start + shape['copy_ticks']}
    if arrangement['ready_at'] > request['deadline']:
        raise Problem('arrangement ready time exceeds the request deadline')
    if arrangement['ready_at'] > window['end']:
        raise Problem('arrangement leaves the evidence window')

    view = timeline.build_view(tx, request, node, rank, window)
    check = timeline.check_arrangement(view, arrangement, include_leases=True)
    alternatives = timeline.search_arrangements(request, node, rank, view, include_leases=True)

    doc = _base_document(admission_id, request, node, rank, window['window'], operator, 'admit')
    doc['note'] = payload.get('note')
    doc['capture_sha256'] = capture_sha
    doc['evidence_limits'] = timeline.evidence_limits(view)
    doc['alternatives'] = alternatives
    doc['span_capacity'] = _span_capacity(view, request)

    if check['fits']:
        plan_name = key(payload.get('plan') or admission_id)
        plan = manual.submit(tx, {'plan': plan_name, 'request': request['request'],
                                  'window': window['window'], 'tick': start,
                                  'gpu_rows': arrangement['gpu_rows'], 'operator': operator})
        doc['status'] = STATUS_ADMITTED
        doc['arrangement'] = arrangement
        doc['plan'] = plan['plan']
        doc['capacity'] = _capacity_summary(check)
        if payload.get('worker'):
            run_id = key(payload.get('run') or f'{admission_id}-run')
            run = execution.run(tx, {'run': run_id, 'plan': plan_name,
                                     'worker': key(payload['worker'])})
            doc['run'] = run['run']
            doc['run_ready_at'] = run['ready_at']
    else:
        blocked, status = _blocked_reason(check, alternatives)
        doc['status'] = status
        doc['arrangement'] = arrangement
        doc['capacity'] = _capacity_summary(check)
        doc['blocked'] = blocked
    return _persist_decision(tx, doc)


def launch_plan(tx, payload):
    """Gate an already-recorded plan against the arena as it is now."""
    object_fields(payload, ('admission', 'plan'), ('worker', 'run', 'operator'))
    admission_id = key(payload['admission'])
    plan = manual.get(tx, payload['plan'])
    request = get_request(tx, plan['request'])
    node = get_machine(tx, request['machine'])
    rank = rank_at(node, plan['rank'])
    if plan['machine'] != node['machine']:
        raise Problem('plan and request use different machines')
    window = get_window(tx, plan['window'])
    quote = plan['quote']
    layout = quote['layout']
    arrangement = {'tick': quote['start'], 'gpu_rows': layout['gpu'],
                   'host_rows': layout['host'], 'copy_bytes': layout['host_copy_bytes'],
                   'copy_ticks': layout['ticks'], 'ready_at': quote['ready_at']}

    view = timeline.build_view(tx, request, node, rank, window)
    check = timeline.check_arrangement(view, arrangement, include_leases=True)
    alternatives = timeline.search_arrangements(request, node, rank, view, include_leases=True)

    operator = key(payload.get('operator') or 'admission-worker')
    doc = _base_document(admission_id, request, node, rank, window['window'], operator,
                        'admission-launch')
    doc['plan'] = plan['plan']
    doc['capture_sha256'] = plan.get('capture_sha256')
    doc['evidence_limits'] = timeline.evidence_limits(view)
    doc['alternatives'] = alternatives
    doc['span_capacity'] = _span_capacity(view, request)
    doc['arrangement'] = arrangement
    doc['capacity'] = _capacity_summary(check)

    if check['fits']:
        run_id = key(payload.get('run') or admission_id)
        worker = key(payload.get('worker') or 'worker-admission')
        run = execution.run(tx, {'run': run_id, 'plan': plan['plan'], 'worker': worker})
        doc['status'] = STATUS_ADMITTED
        doc['run'] = run['run']
        doc['run_ready_at'] = run['ready_at']
        doc['result_sha256'] = run['result_sha256']
    else:
        blocked, status = _blocked_reason(check, alternatives)
        doc['status'] = status
        doc['blocked'] = blocked
    return _persist_decision(tx, doc)


def show(tx, payload):
    object_fields(payload, ('request', 'admission'))
    return tx.require('admission', key(payload['request']), key(payload['admission']))


def list_for(tx, payload):
    object_fields(payload, ('request',))
    name = key(payload['request'])
    return {'request': name, 'admissions': tx.scan('admission', name)}


def request_status(tx, payload):
    """Reconnect projection: everything a caller needs to tell wait from done."""
    object_fields(payload, ('request',))
    name = key(payload['request'])
    request = get_request(tx, name)
    admissions = tx.scan('admission', name)
    plans = [row for row in tx.scan('plan', '') if row['request'] == name]
    runs = [row for row in tx.scan('run', '') if row['request'] == name]
    deliveries = tx.scan('delivery', name)
    receipts = tx.scan('receipt', name)
    acks = tx.scan('ack', name)
    admitted = [doc for doc in admissions if doc['status'] == STATUS_ADMITTED]
    held = [doc for doc in admissions if doc['status'] == STATUS_HELD]
    waiting = [doc for doc in admissions if doc['status'] == STATUS_WAITING]
    if deliveries and receipts:
        outcome = 'completed'
    elif admitted and runs:
        outcome = 'launched'
    elif admitted:
        outcome = 'admitted'
    elif waiting:
        outcome = 'waiting'
    elif held:
        outcome = 'held'
    else:
        outcome = 'no_admission'
    return {
        'request': name, 'rank': request['rank'], 'arrive': request['arrive'],
        'deadline': request['deadline'], 'outcome': outcome,
        'completed_distinguishable_from_wait': outcome in ('completed', 'held', 'waiting'),
        'admissions': admissions, 'plans': [row['plan'] for row in plans],
        'runs': [{'run': row['run'], 'ready_at': row['ready_at'], 'result_sha256': row['result_sha256']}
                 for row in runs],
        'deliveries': deliveries,
        'receipts': [{'delivery': row['delivery'], 'consumer': row['consumer'],
                      'at': row['at'], 'receipt_sha256': row['receipt_sha256']} for row in receipts],
        'acks': acks,
        'wait_replies': [{'admission': doc['admission'], 'status': doc['status'],
                          'blocked': doc['blocked'], 'alternatives': doc['alternatives']}
                         for doc in held + waiting],
    }
