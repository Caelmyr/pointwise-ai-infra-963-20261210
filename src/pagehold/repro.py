"""One-command offline reproduction of the shift review and probe-4 admission.

Runs four fresh ledgers under ``workdir`` using the same durable operation
table as the CLI and HTTP entry points:

1. ``review`` over obs-a + obs-b reproduces the identical-dashboard /
   different-source-disposition finding and the rank/time/source evidence.
2. The chosen probe-4 strategy (3 GPU rows + 1 host row at tick 4 on
   obs-b) is admitted, executed for real, published, read and acknowledged;
   the compliant wait alternative (4 GPU rows at tick 6) is run too.
3. A second ledger leaves the naive plan first, then loads
   ``sample_data/outside-lease.json`` through the existing bypass-lease
   entry and launches while the lease is active: the gated entry persists a
   ``held`` reply, creates no over-capacity run, and a reconnect reads the
   hold; the only compliant recovery completes with a real receipt.
4. A third ledger adds a second overlapping lease to reach the
   no-arrangement branch: a durable ``waiting`` result readable after
   reconnect and distinguishable from completion.

The function raises ``Problem`` with the failed check name when any
acceptance assertion does not hold.
"""
import json
from pathlib import Path

from .ops import import_trace, invoke
from .scenarios import SAMPLE, read_trace
from .storage import Problem, Store

REPO_ROOT = Path(__file__).resolve().parents[2]
OUTSIDE_LEASE = REPO_ROOT / 'sample_data' / 'outside-lease.json'
EXPECTED_VECTOR = [7, 13, 25, 49]


def _fresh_store(workdir, name):
    path = Path(workdir) / name
    for suffix in ('', '-wal', '-shm'):
        target = Path(str(path) + suffix)
        if target.exists():
            target.unlink()
    return Store(path), path


def _checks():
    return []


def _record(checks, name, ok, **detail):
    checks.append({'check': name, 'ok': bool(ok), 'detail': detail})
    if not ok:
        raise Problem(f'reproduction check failed: {name} {detail}')


def _ack_chain(store, request, delivery, consumer, at):
    receipt = invoke(store, 'pull', {'request': request, 'delivery': delivery,
                                     'consumer': consumer, 'at': at})
    ack = invoke(store, 'ack', {'request': request, 'delivery': delivery,
                                'consumer': consumer, 'at': at,
                                'receipt_sha256': receipt['receipt_sha256']})
    verified = invoke(store, 'verify-receipt', {'request': request, 'delivery': delivery,
                                               'consumer': consumer})
    return receipt, ack, verified


def scenario_review_and_delivery(workdir):
    checks = []
    store, path = _fresh_store(workdir, 'probe4-main.sqlite3')
    imported = import_trace(store, read_trace(SAMPLE))
    _record(checks, 'trace-imported-59-rows', imported['imported'] == 59, imported=imported)

    review = invoke(store, 'review', {'request': 'probe-4'})
    comp = review['comparison']
    by_window = {w['window']: w for w in review['windows']}
    _record(checks, 'two-windows-reviewed', set(by_window) == {'obs-a', 'obs-b'},
            windows=list(by_window))
    _record(checks, 'dashboards-identical', comp['dashboard_metrics_identical'] is True,
            code=comp['conclusion_code'])
    _record(checks, 'verdict-is-same-dashboard-different-disposition',
            comp['conclusion_code'] == 'SAME_DASHBOARD_DIFFERENT_DISPOSITION',
            headline=comp['headline'])
    _record(checks, 'naive-disposition-diverges',
            comp['windows_support_same_naive_disposition'] is False,
            per_window=comp['naive_disposition_by_window'])

    a, b = by_window['obs-a'], by_window['obs-b']
    _record(checks, 'obs-a-naive-gpu4-at4-supported',
            a['naive_host_quote_disposition']['device_reconciled_fits'] is True
            and a['earliest_arrangement'] ==
            {'tick': 4, 'gpu_rows': 4, 'host_rows': 0, 'copy_bytes': 0, 'copy_ticks': 1,
             'ready_at': 5, 'peak_required_total_pages': 7, 'peak_slack_pages': 1})
    naive_b = b['naive_host_quote_disposition']
    _record(checks, 'obs-b-naive-gpu4-at4-rejected-by-device-evidence',
            naive_b['device_reconciled_fits'] is False
            and naive_b['contradicted_by_device_evidence'] is True
            and [(r['tick'], r['required_total_pages'], r['fits'])
                 for r in naive_b['device_reconciled_check']['per_tick']] == [(4, 9, False)])
    buffers_b = {item['buffer']: item for item in b['reconciliation']['buffers']}
    _record(checks, 'obs-b-buffer-identity-swap-exposed',
            buffers_b['tile-u']['agreement'] == 'device_released_later'
            and buffers_b['tile-u']['discrepancy_ticks'] == 2
            and buffers_b['tile-v']['agreement'] == 'device_released_earlier'
            and buffers_b['tile-v']['discrepancy_ticks'] == -2)
    _record(checks, 'meter-corroborates-fences-every-tick',
            all(row['meter_matches_device_reconstruction'] is True
                for row in b['reconciliation']['tick_occupancy']
                if row['allocator_observed'] and row['meter_buffer_pages'] is not None)
            and b['reconciliation']['sampling_gaps'] == [])
    _record(checks, 'obs-b-earliest-is-early-host-split',
            b['earliest_arrangement'] ==
            {'tick': 4, 'gpu_rows': 3, 'host_rows': 1, 'copy_bytes': 8, 'copy_ticks': 1,
             'ready_at': 5, 'peak_required_total_pages': 8, 'peak_slack_pages': 0})

    # Chosen scheme: admit the early host split on the device-reconciled obs-b.
    admitted = invoke(store, 'admit', {'admission': 'probe4-split-admit', 'request': 'probe-4',
                                       'window': 'obs-b', 'tick': 4, 'gpu_rows': 3,
                                       'operator': 'oncall', 'plan': 'probe4-split'})
    _record(checks, 'chosen-split-admitted', admitted['status'] == 'admitted'
            and admitted['plan'] == 'probe4-split' and admitted['run'] is None,
            status=admitted['status'], arrangement=admitted['arrangement'])
    run = invoke(store, 'launch', {'run': 'probe4-split-run', 'plan': 'probe4-split',
                                   'worker': 'worker-a'})
    _record(checks, 'chosen-run-real-vector', run['values'] == EXPECTED_VECTOR
            and run['ready_at'] == 5 and run['gpu_rows'] == 3
            and run['host_copy_bytes'] == 8, values=run['values'])
    delivery = invoke(store, 'publish', {'delivery': 'probe4-split-result',
                                          'request': 'probe-4', 'run': 'probe4-split-run'})
    _record(checks, 'chosen-delivery-vector', delivery['values'] == EXPECTED_VECTOR
            and delivery['host_copy_bytes'] == 8)
    receipt, ack, verified = _ack_chain(store, 'probe-4', 'probe4-split-result', 'frontend', 5)
    _record(checks, 'chosen-client-receipt-and-ack',
            receipt['values'] == EXPECTED_VECTOR and ack['result_rows'] == 4
            and verified['verified_rows'] == 4
            and ack['receipt_sha256'] == receipt['receipt_sha256'],
            receipt_sha=receipt['receipt_sha256'], payload_sha=delivery['payload_sha256'])
    regions = invoke(store, 'workspace', {'run': 'probe4-split-run'})['regions']
    _record(checks, 'chosen-workspace-shape',
            [(r['region'], r['pages'], r['reserved_bytes'], r['wire_bytes']) for r in regions]
            == [('gpu', 3, 48, 24), ('host', 1, 16, 8)], regions=regions)

    # Alternative compliant arrangement on the same input: wait for local space.
    wait_admit = invoke(store, 'admit', {'admission': 'probe4-wait-admit', 'request': 'probe-4',
                                         'window': 'obs-b', 'tick': 6, 'gpu_rows': 4,
                                         'operator': 'oncall', 'plan': 'probe4-wait'})
    _record(checks, 'wait-alternative-admitted', wait_admit['status'] == 'admitted'
            and wait_admit['arrangement']['ready_at'] == 7)
    wait_run = invoke(store, 'launch', {'run': 'probe4-wait-run', 'plan': 'probe4-wait',
                                       'worker': 'worker-a'})
    wait_delivery = invoke(store, 'publish', {'delivery': 'probe4-wait-result',
                                              'request': 'probe-4', 'run': 'probe4-wait-run'})
    wait_receipt = invoke(store, 'pull', {'delivery': 'probe4-wait-result',
                                          'request': 'probe-4', 'consumer': 'frontend', 'at': 7})
    compare = invoke(store, 'compare-runs', {'left': 'probe4-split-run',
                                              'right': 'probe4-wait-run'})
    wait_regions = invoke(store, 'workspace', {'run': 'probe4-wait-run'})['regions']
    _record(checks, 'alternative-same-vector-different-cost',
            wait_run['values'] == EXPECTED_VECTOR and wait_delivery['values'] == EXPECTED_VECTOR
            and wait_receipt['values'] == EXPECTED_VECTOR
            and compare['equal_outputs'] is True
            and [(r['ready_at'], r['host_copy_bytes'], r['gpu_rows']) for r in compare['runs']]
            == [(5, 8, 3), (7, 0, 4)]
            and [(r['region'], r['pages'], r['reserved_bytes'], r['wire_bytes']) for r in wait_regions]
            == [('gpu', 4, 64, 32), ('host', 0, 0, 0)],
            compare=compare['runs'], wait_regions=wait_regions)
    report = invoke(store, 'service-report', {'request': 'probe-4'})
    _record(checks, 'service-report-accounts-accepted-transfer',
            report['total_accepted_transfer'] == 8
            and report['clients'][0]['read_latency'] == 1
            and report['clients'][0]['ready_slack'] == 2, service_report=report)
    return {'ledger': str(path), 'checks': checks,
            'chosen': {'delivery': 'probe4-split-result', 'values': EXPECTED_VECTOR,
                       'ready_at': 5, 'read_at': 5, 'receipt_sha256': receipt['receipt_sha256'],
                       'payload_sha256': delivery['payload_sha256'],
                       'gpu_pages': 3, 'host_pages': 1, 'copy_bytes': 8},
            'alternative': {'delivery': 'probe4-wait-result', 'values': EXPECTED_VECTOR,
                            'ready_at': 7, 'read_at': 7, 'gpu_pages': 4, 'host_pages': 0,
                            'copy_bytes': 0}}


def scenario_lease_hold_and_recovery(workdir):
    checks = []
    store, path = _fresh_store(workdir, 'probe4-lease.sqlite3')
    import_trace(store, read_trace(SAMPLE))
    invoke(store, 'plan', {'plan': 'probe4-naive', 'request': 'probe-4', 'window': 'obs-b',
                           'tick': 4, 'gpu_rows': 4, 'operator': 'scheduler'})
    lease_payload = json.loads(OUTSIDE_LEASE.read_text(encoding='utf-8'))
    lease = invoke(store, 'outside-lease', lease_payload)
    _record(checks, 'outside-lease-submitted-through-existing-entry',
            lease['lease'] == 'trace-capture-9' and lease['pages'] == 3
            and lease['starts'] == 4 and lease['ends'] == 8, lease=lease)
    live = invoke(store, 'live-arena', {'machine': 'station-7', 'rank': 'east',
                                        'starts': 4, 'ends': 8})
    _record(checks, 'live-arena-shows-lease-pressure', live['peak'] == 3
            and [row['lease'] for row in live['leases']] == ['trace-capture-9'], live=live)

    hold = invoke(store, 'admission-launch', {'admission': 'probe4-lease-hold',
                                              'plan': 'probe4-naive', 'worker': 'worker-a',
                                              'run': 'probe4-naive-run', 'operator': 'oncall'})
    _record(checks, 'lease-active-plan-is-held-not-executed',
            hold['status'] == 'held' and hold['run'] is None
            and hold['blocked']['reason_code'] == 'REQUESTED_ARRANGEMENT_OVER_CAPACITY'
            and [(o['tick'], o['required_total_pages']) for o in hold['blocked']['overflow_ticks']]
            == [(4, 12)], hold_status=hold['status'])
    _record(checks, 'hold-lists-only-late-split',
            [(a['tick'], a['gpu_rows'], a['host_rows'], a['ready_at'], a['copy_bytes'])
             for a in hold['alternatives']] == [(6, 3, 1, 7, 8), (6, 2, 2, 7, 16)],
            alternatives=hold['alternatives'])

    # Reconnect with a brand-new Store/connection and read the durable reply.
    reopened = Store(path)
    readback = invoke(reopened, 'admission', {'request': 'probe-4',
                                               'admission': 'probe4-lease-hold'})
    _record(checks, 'hold-survives-reconnect', readback == hold and readback['status'] == 'held',
            readback_status=readback['status'])
    status = invoke(reopened, 'request-status', {'request': 'probe-4'})
    _record(checks, 'reconnect-status-distinguishes-hold',
            status['outcome'] == 'held' and status['deliveries'] == []
            and status['runs'] == []
            and [w['status'] for w in status['wait_replies']] == ['held'], outcome=status['outcome'])
    try:
        invoke(reopened, 'run', {'run': 'probe4-naive-run'})
        _record(checks, 'blocked-run-never-created', False)
    except Problem as error:
        _record(checks, 'blocked-run-never-created', 'unknown run' in str(error), error=str(error))

    # Operator accepts the only arrangement that really fits while the lease is live.
    recover = invoke(store, 'admit', {'admission': 'probe4-recover', 'request': 'probe-4',
                                      'window': 'obs-b', 'tick': 6, 'gpu_rows': 3,
                                      'operator': 'oncall', 'plan': 'probe4-recover'})
    _record(checks, 'recovery-arrangement-admitted', recover['status'] == 'admitted'
            and recover['capacity']['peak_slack_pages'] == 0)
    run = invoke(store, 'launch', {'run': 'probe4-recover-run', 'plan': 'probe4-recover',
                                   'worker': 'worker-a'})
    delivery = invoke(store, 'publish', {'delivery': 'probe4-recover-result',
                                        'request': 'probe-4', 'run': 'probe4-recover-run'})
    receipt, ack, verified = _ack_chain(store, 'probe-4', 'probe4-recover-result',
                                        'frontend', 7)
    _record(checks, 'recovery-delivers-real-vector-and-receipt',
            run['values'] == EXPECTED_VECTOR and delivery['values'] == EXPECTED_VECTOR
            and receipt['values'] == EXPECTED_VECTOR and ack['result_rows'] == 4
            and verified['verified_rows'] == 4, receipt_sha=receipt['receipt_sha256'])
    final_status = invoke(Store(path), 'request-status', {'request': 'probe-4'})
    _record(checks, 'final-status-completed-but-hold-record-kept',
            final_status['outcome'] == 'completed'
            and {a['admission']: a['status'] for a in final_status['admissions']}
            == {'probe4-lease-hold': 'held', 'probe4-recover': 'admitted'}
            and [w['admission'] for w in final_status['wait_replies']] == ['probe4-lease-hold'],
            outcome=final_status['outcome'])
    return {'ledger': str(path), 'checks': checks,
            'hold_admission': 'probe4-lease-hold',
            'recovery': {'delivery': 'probe4-recover-result', 'values': EXPECTED_VECTOR,
                         'ready_at': 7, 'receipt_sha256': receipt['receipt_sha256']}}


def scenario_dead_end_wait(workdir):
    checks = []
    store, path = _fresh_store(workdir, 'probe4-deadend.sqlite3')
    import_trace(store, read_trace(SAMPLE))
    invoke(store, 'plan', {'plan': 'probe4-naive', 'request': 'probe-4', 'window': 'obs-b',
                           'tick': 4, 'gpu_rows': 4, 'operator': 'scheduler'})
    invoke(store, 'outside-lease', json.loads(OUTSIDE_LEASE.read_text(encoding='utf-8')))
    second = {'machine': 'station-7', 'rank': 'east', 'lease': 'trace-capture-10',
              'pages': 3, 'starts': 4, 'ends': 8, 'owner': 'profiler'}
    invoke(store, 'outside-lease', second)
    dead = invoke(store, 'admission-launch', {'admission': 'probe4-dead-wait',
                                              'plan': 'probe4-naive'})
    _record(checks, 'no-arrangement-persists-waiting',
            dead['status'] == 'waiting'
            and dead['blocked']['reason_code'] == 'NO_LAUNCHABLE_ARRANGEMENT'
            and dead['alternatives'] == [] and dead['run'] is None,
            status=dead['status'], code=dead['blocked']['reason_code'])
    span = dead['span_capacity']
    _record(checks, 'wait-record-shows-exhausted-ticks',
            [(r['tick'], r['occupied_total_pages'], r['movable_free_pages']) for r in span]
            == [(4, 11, -3), (5, 11, -3), (6, 8, 0)]
            and all(r['movable_free_pages'] < 2 for r in span), span=span)
    readback = invoke(Store(path), 'admission', {'request': 'probe-4',
                                                  'admission': 'probe4-dead-wait'})
    status = invoke(Store(path), 'request-status', {'request': 'probe-4'})
    _record(checks, 'waiting-reconnect-readable-and-not-completion',
            readback['status'] == 'waiting' and status['outcome'] == 'waiting'
            and status['deliveries'] == [] and status['runs'] == []
            and status['wait_replies'][0]['blocked']['reason_code']
            == 'NO_LAUNCHABLE_ARRANGEMENT', outcome=status['outcome'])
    return {'ledger': str(path), 'checks': checks, 'waiting_admission': 'probe4-dead-wait'}


def run_repro(workdir='state/repro'):
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    main = scenario_review_and_delivery(workdir)
    lease = scenario_lease_hold_and_recovery(workdir)
    dead = scenario_dead_end_wait(workdir)
    scenarios = [main, lease, dead]
    total_checks = sum(len(item['checks']) for item in scenarios)
    passed = sum(1 for item in scenarios for check in item['checks'] if check['ok'])
    report = {'command': 'python3 -m pagehold repro', 'python': '3.11 stdlib only',
              'workdir': str(workdir.resolve()), 'checks_passed': passed,
              'checks_total': total_checks, 'all_passed': passed == total_checks,
              'scenarios': [{'name': name, 'ledger': item['ledger'], 'checks': item['checks'],
                             **{k: v for k, v in item.items()
                                if k not in ('checks', 'ledger')}}
                            for name, item in (('review-and-probe4-delivery', main),
                                               ('lease-hold-and-recovery', lease),
                                               ('no-arrangement-wait', dead))]}
    return report
