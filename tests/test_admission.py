"""Regression tests for the evidence review and durable admission flow."""
import json
import threading
import urllib.request
from contextlib import redirect_stdout
from io import StringIO
from tempfile import TemporaryDirectory
from unittest import TestCase

from pagehold.__main__ import main
from pagehold.ops import invoke
from pagehold.repro import EXPECTED_VECTOR, run_repro
from pagehold.storage import Problem, Store
from support import Scene


def admit_split(call, admission='probe4-split-admit', **overrides):
    payload = {'admission': admission, 'request': 'probe-4', 'window': 'obs-b',
               'tick': 4, 'gpu_rows': 3, 'operator': 'oncall', 'plan': 'probe4-split'}
    payload.update(overrides)
    return call('admit', **payload)


class TestEvidenceReview(Scene):
    def test_review_explains_identical_dashboard_different_disposition(self):
        d = self.call('review', request='probe-4')
        comp = d['comparison']
        self.assertTrue(comp['dashboard_metrics_identical'])
        self.assertEqual(comp['conclusion_code'], 'SAME_DASHBOARD_DIFFERENT_DISPOSITION')
        self.assertFalse(comp['windows_support_same_naive_disposition'])
        by = {w['window']: w for w in d['windows']}
        self.assertEqual(set(by), {'obs-a', 'obs-b'})

        a, b = by['obs-a'], by['obs-b']
        naive_a = a['naive_host_quote_disposition']
        naive_b = b['naive_host_quote_disposition']
        self.assertTrue(naive_a['host_quote']['allows'])
        self.assertTrue(naive_a['device_reconciled_fits'])
        self.assertTrue(naive_b['host_quote']['allows'])  # frozen host quote still says yes
        self.assertFalse(naive_b['device_reconciled_fits'])
        self.assertTrue(naive_b['contradicted_by_device_evidence'])
        self.assertEqual([(r['tick'], r['required_total_pages'], r['fits'])
                          for r in naive_b['device_reconciled_check']['per_tick']],
                         [(4, 9, False)])

        buffers = {item['buffer']: item for item in b['reconciliation']['buffers']}
        self.assertEqual(buffers['tile-u']['agreement'], 'device_released_later')
        self.assertEqual(buffers['tile-u']['discrepancy_ticks'], 2)
        self.assertEqual(buffers['tile-v']['agreement'], 'device_released_earlier')
        self.assertEqual(buffers['tile-v']['discrepancy_ticks'], -2)

        t4 = next(row for row in b['reconciliation']['tick_occupancy'] if row['tick'] == 4)
        self.assertEqual((t4['host_forecast_buffer_pages'],
                          t4['device_effective_buffer_pages'],
                          t4['meter_buffer_pages']), (1, 3, 3))
        self.assertTrue(t4['meter_matches_device_reconstruction'])
        self.assertEqual(b['reconciliation']['sampling_gaps'], [])

        self.assertEqual(a['earliest_arrangement'],
                         {'tick': 4, 'gpu_rows': 4, 'host_rows': 0, 'copy_bytes': 0,
                          'copy_ticks': 1, 'ready_at': 5, 'peak_required_total_pages': 7,
                          'peak_slack_pages': 1})
        self.assertEqual(b['earliest_arrangement'],
                         {'tick': 4, 'gpu_rows': 3, 'host_rows': 1, 'copy_bytes': 8,
                          'copy_ticks': 1, 'ready_at': 5, 'peak_required_total_pages': 8,
                          'peak_slack_pages': 0})

        # The peer west rank carries the same identity swap; the pooled dashboard
        # cancels the east/west time redistribution, but the entry exposes both.
        west_b = next(r for r in b['all_rank_evidence'] if r['rank'] == 'west')
        west_buffers = {item['buffer']: item for item in west_b['buffers']}
        self.assertEqual(west_buffers['tile-u']['agreement'], 'device_released_later')
        self.assertEqual(west_buffers['tile-u']['discrepancy_ticks'], 2)
        self.assertEqual(west_buffers['tile-v']['agreement'], 'device_released_earlier')
        self.assertEqual(west_b['meter_mismatch_ticks'], [])
        self.assertEqual(west_b['meter_corroborated_ticks'], list(range(0, 8)))

    def test_review_accepts_single_window_and_comma_list(self):
        single = self.call('review', request='probe-4', window='obs-b')
        self.assertEqual([w['window'] for w in single['windows']], ['obs-b'])
        listed = self.call('review', request='probe-4', windows='obs-a,obs-b')
        self.assertEqual([w['window'] for w in listed['windows']], ['obs-a', 'obs-b'])
        listed_json = self.call('review', request='probe-4', windows=['obs-b', 'obs-a'])
        self.assertEqual([w['window'] for w in listed_json['windows']], ['obs-a', 'obs-b'])

    def test_sampling_gap_is_shown_and_does_not_invent_meter_values(self):
        self.new_window('gappy', begin=0, end=8)
        self.call('anchor', window='gappy', rank='east', idle=40, probe='probe-gap')
        for tick, count in enumerate((44, 44, 44, 44)):
            self.call('sample', window='gappy', rank='east', tick=tick, count=count)
        self.call('host', window='gappy', rank='east', buffer='tile-u', pages=3,
                  enter=0, expected_free=4)
        self.call('fence', window='gappy', rank='east', buffer='tile-u',
                  completed=6, queue='stream-0')
        self.call('seal', window='gappy')

        report = self.call('review', request='probe-4', window='gappy')
        window = report['windows'][0]
        self.assertEqual(window['reconciliation']['sampling_gaps'],
                         [{'begin': 4, 'end': 8}])
        self.assertTrue(any('[4,8)' in line for line in window['evidence_limits']))
        missing = [row for row in window['reconciliation']['tick_occupancy']
                   if row['tick'] >= 4]
        self.assertTrue(all(row['meter_calibrated_total_pages'] is None for row in missing))
        # Event evidence still supports the exact-fit early split at tick 4.
        self.assertEqual(window['earliest_arrangement']['tick'], 4)
        self.assertEqual(window['earliest_arrangement']['gpu_rows'], 3)

    def test_same_entry_works_after_renamed_buffers_window_and_shuffled_order(self):
        self.call('machine', machine='station-x',
                  ranks=[{'rank': 'east', 'pages': 8, 'base': 2, 'page_bytes': 16}],
                  host={'pages': 2, 'copy_bytes_per_tick': 16})
        self.call('request', request='portable-1', machine='station-x', rank='east',
                  arrive=4, deadline=7, max_host_copy=16, values=[2, 4, 8, 16],
                  model={'gain': 3, 'bias': 1, 'clamp_low': -1024, 'clamp_high': 1024})
        self.call('window', window='inspection-z', machine='station-x', begin=0, end=8)
        # Deliberately out-of-order ingestion: samples reverse, fences before hosts,
        # and the renamed buffers carry the same swapped release pattern as obs-b.
        for tick in range(7, -1, -1):
            count = {0: 44, 1: 44, 2: 44, 3: 44, 4: 43, 5: 43, 6: 40, 7: 40}[tick]
            self.call('sample', window='inspection-z', rank='east', tick=tick, count=count)
        self.call('anchor', window='inspection-z', rank='east', idle=40, probe='probe-z')
        self.call('fence', window='inspection-z', rank='east', buffer='beta',
                  completed=4, queue='q-z')
        self.call('fence', window='inspection-z', rank='east', buffer='alpha',
                  completed=6, queue='q-z')
        self.call('host', window='inspection-z', rank='east', buffer='beta', pages=1,
                  enter=0, expected_free=6)
        self.call('host', window='inspection-z', rank='east', buffer='alpha', pages=3,
                  enter=0, expected_free=4)
        self.call('seal', window='inspection-z')

        review = self.call('review', request='portable-1')
        self.assertEqual([w['window'] for w in review['windows']], ['inspection-z'])
        window = review['windows'][0]
        by_buffer = {b['buffer']: b for b in window['reconciliation']['buffers']}
        self.assertEqual(by_buffer['alpha']['agreement'], 'device_released_later')
        self.assertEqual(by_buffer['beta']['agreement'], 'device_released_earlier')
        self.assertFalse(window['naive_host_quote_disposition']['device_reconciled_fits'])
        self.assertEqual(window['earliest_arrangement'],
                         {'tick': 4, 'gpu_rows': 3, 'host_rows': 1, 'copy_bytes': 8,
                          'copy_ticks': 1, 'ready_at': 5, 'peak_required_total_pages': 8,
                          'peak_slack_pages': 0})

        decision = self.call('admit', admission='portable-admit', request='portable-1',
                             window='inspection-z', tick=4, gpu_rows=3, operator='oncall',
                             plan='portable-split')
        self.assertEqual(decision['status'], 'admitted')
        run = self.call('launch', run='portable-run', plan='portable-split', worker='w')
        self.assertEqual(run['values'], EXPECTED_VECTOR)
        delivery = self.call('publish', delivery='portable-out', request='portable-1',
                            run='portable-run')
        receipt = self.call('pull', delivery='portable-out', request='portable-1',
                           consumer='frontend', at=5)
        self.assertEqual(delivery['values'], EXPECTED_VECTOR)
        self.assertEqual(receipt['values'], EXPECTED_VECTOR)


class TestAdmissionLifecycle(Scene):
    def test_chosen_split_runs_to_client_receipt_and_ack(self):
        decision = admit_split(self.call)
        self.assertEqual(decision['status'], 'admitted')
        self.assertEqual(decision['plan'], 'probe4-split')
        self.assertIsNone(decision['run'])
        run = self.call('launch', run='probe4-split-run', plan='probe4-split', worker='worker-a')
        self.assertEqual(run['values'], EXPECTED_VECTOR)
        self.assertEqual((run['ready_at'], run['gpu_rows'], run['host_copy_bytes']), (5, 3, 8))
        delivery = self.call('publish', delivery='probe4-split-result', request='probe-4',
                             run='probe4-split-run')
        receipt = self.call('pull', delivery='probe4-split-result', request='probe-4',
                            consumer='frontend', at=5)
        ack = self.call('ack', request='probe-4', delivery='probe4-split-result',
                        consumer='frontend', at=5, receipt_sha256=receipt['receipt_sha256'])
        self.assertEqual(ack['result_rows'], 4)
        status = self.call('request-status', request='probe-4')
        self.assertEqual(status['outcome'], 'completed')
        self.assertEqual(status['receipts'][0]['receipt_sha256'], receipt['receipt_sha256'])
        totals = self.call('receipt-totals', request='probe-4')
        self.assertEqual(totals['delivered_host_copy_bytes'], 8)

    def test_infeasible_admit_persists_held_without_plan_or_run(self):
        decision = self.call('admit', admission='naive-overflow', request='probe-4',
                             window='obs-b', tick=4, gpu_rows=4, operator='oncall')
        self.assertEqual(decision['status'], 'held')
        self.assertEqual(decision['blocked']['reason_code'],
                         'REQUESTED_ARRANGEMENT_OVER_CAPACITY')
        self.assertEqual([(o['tick'], o['required_total_pages'])
                          for o in decision['blocked']['overflow_ticks']], [(4, 9)])
        self.assertIsNone(decision['plan'])
        self.assertEqual(self.call('manual-plans', request='probe-4')['plans'], [])
        reconnected = Store(self.location)
        again = invoke(reconnected, 'admission',
                       {'request': 'probe-4', 'admission': 'naive-overflow'})
        self.assertEqual(again['status'], 'held')
        status = invoke(reconnected, 'request-status', {'request': 'probe-4'})
        self.assertEqual(status['outcome'], 'held')
        self.assertEqual(status['runs'], [])
        self.assertEqual(status['deliveries'], [])

    def test_admission_launch_gates_existing_plan_after_lease_and_holds(self):
        self.call('plan', plan='probe4-naive', request='probe-4', window='obs-b',
                  tick=4, gpu_rows=4, operator='scheduler')
        self.lease(name='trace-capture-9', pages=3, start=4, end=8, owner='profiler')
        hold = self.call('admission-launch', admission='probe4-lease-hold',
                         plan='probe4-naive', worker='worker-a', run='probe4-naive-run')
        self.assertEqual(hold['status'], 'held')
        self.assertEqual(hold['blocked']['reason_code'],
                         'REQUESTED_ARRANGEMENT_OVER_CAPACITY')
        self.assertEqual([(o['tick'], o['required_total_pages'])
                          for o in hold['blocked']['overflow_ticks']], [(4, 12)])
        self.assertIsNone(hold['run'])
        self.assertEqual([(a['tick'], a['gpu_rows'], a['ready_at']) for a in hold['alternatives']],
                         [(6, 3, 7), (6, 2, 7)])
        with self.assertRaisesRegex(Problem, 'unknown run'):
            self.call('run', run='probe4-naive-run')
        self.assertEqual(self.call('deliveries', request='probe-4')['deliveries'], [])

        # Reconnect through a fresh Store and read the wait reply.
        reopened = Store(self.location)
        readback = invoke(reopened, 'admission',
                           {'request': 'probe-4', 'admission': 'probe4-lease-hold'})
        self.assertEqual(readback, hold)
        status = invoke(reopened, 'request-status', {'request': 'probe-4'})
        self.assertEqual(status['outcome'], 'held')
        self.assertEqual(status['wait_replies'][0]['admission'], 'probe4-lease-hold')

        # Recovery: the one arrangement that physically fits while the lease is live.
        recovery = self.call('admit', admission='probe4-recover', request='probe-4',
                             window='obs-b', tick=6, gpu_rows=3, operator='oncall',
                             plan='probe4-recover')
        self.assertEqual(recovery['status'], 'admitted')
        run = self.call('launch', run='probe4-recover-run', plan='probe4-recover',
                        worker='worker-a')
        delivery = self.call('publish', delivery='probe4-recover-result', request='probe-4',
                             run='probe4-recover-run')
        receipt = self.call('pull', delivery='probe4-recover-result', request='probe-4',
                            consumer='frontend', at=7)
        self.assertEqual(run['values'], EXPECTED_VECTOR)
        self.assertEqual(delivery['values'], EXPECTED_VECTOR)
        self.assertEqual(receipt['values'], EXPECTED_VECTOR)
        final = self.call('request-status', request='probe-4')
        self.assertEqual(final['outcome'], 'completed')
        statuses = {a['admission']: a['status'] for a in final['admissions']}
        self.assertEqual(statuses['probe4-lease-hold'], 'held')
        self.assertEqual(statuses['probe4-recover'], 'admitted')
        self.assertEqual([w['admission'] for w in final['wait_replies']],
                         ['probe4-lease-hold'])

    def test_double_lease_reaches_durable_waiting_without_arrangement(self):
        self.call('plan', plan='probe4-naive', request='probe-4', window='obs-b',
                  tick=4, gpu_rows=4, operator='scheduler')
        self.lease(name='trace-capture-9', pages=3, start=4, end=8, owner='profiler')
        self.call('outside-lease', machine='station-7', rank='east', lease='trace-capture-10',
                  owner='profiler', pages=3, starts=4, ends=8)
        dead = self.call('admission-launch', admission='probe4-dead-wait',
                         plan='probe4-naive')
        self.assertEqual(dead['status'], 'waiting')
        self.assertEqual(dead['blocked']['reason_code'], 'NO_LAUNCHABLE_ARRANGEMENT')
        self.assertEqual(dead['alternatives'], [])
        self.assertIsNone(dead['run'])
        status = invoke(Store(self.location), 'request-status', {'request': 'probe-4'})
        self.assertEqual(status['outcome'], 'waiting')
        self.assertEqual(status['deliveries'], [])
        self.assertEqual(status['runs'], [])

    def test_execution_boundary_gate_refuses_over_capacity_even_via_plain_launch(self):
        # The old plan entry only quotes the frozen host forecast; the worker
        # launch boundary now re-checks reconciled evidence + live leases.
        self.call('plan', plan='probe4-naive', request='probe-4', window='obs-b',
                  tick=4, gpu_rows=4, operator='scheduler')
        with self.assertRaisesRegex(Problem, 'exceeds physical pages'):
            self.call('launch', run='probe4-naive-run', plan='probe4-naive', worker='worker-a')
        self.lease(name='trace-capture-9', pages=3, start=4, end=8, owner='profiler')
        with self.assertRaisesRegex(Problem, r'required 12 > 8'):
            self.call('launch', run='probe4-naive-run', plan='probe4-naive', worker='worker-a')
        with self.assertRaisesRegex(Problem, 'unknown run'):
            self.call('run', run='probe4-naive-run')
        # A compliant split still crosses the same boundary and executes.
        decision = self.call('admit', admission='probe4-recover', request='probe-4',
                             window='obs-b', tick=6, gpu_rows=3, operator='oncall',
                             plan='probe4-recover')
        self.assertEqual(decision['status'], 'admitted')
        run = self.call('launch', run='probe4-recover-run', plan='probe4-recover',
                        worker='worker-a')
        self.assertEqual(run['values'], EXPECTED_VECTOR)
        self.assertEqual(run['ready_at'], 7)

    def test_admit_retry_is_idempotent_and_conflicting_retry_rejected(self):
        first = admit_split(self.call)
        second = admit_split(self.call)
        self.assertEqual(first, second)
        self.assertEqual(len(self.call('manual-plans', request='probe-4')['plans']), 1)
        with self.assertRaisesRegex(Problem, 'different data'):
            admit_split(self.call, tick=5)

    def test_capacity_view_breaks_out_each_layer(self):
        plain = self.call('capacity-view', request='probe-4', window='obs-b',
                          tick=4, gpu_rows=4, include_leases=False)
        self.assertFalse(plain['check']['fits'])
        self.assertEqual(plain['check']['peak_required_total_pages'], 9)
        self.lease(name='trace-capture-9', pages=3, start=4, end=8)
        leased = self.call('capacity-view', request='probe-4', window='obs-b',
                           tick=4, gpu_rows=4, include_leases=True)
        self.assertFalse(leased['check']['fits'])
        self.assertEqual(leased['check']['peak_required_total_pages'], 12)
        tick4 = next(row for row in leased['check']['per_tick'] if row['tick'] == 4)
        self.assertEqual((tick4['resident_base_pages'], tick4['window_buffer_pages'],
                          tick4['live_lease_pages'], tick4['gpu_workspace_pages']),
                         (2, 3, 3, 4))

    def test_new_ops_are_served_over_http(self):
        from pagehold.httpd import server
        listener = server(self.store, '127.0.0.1', 0)
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        self.addCleanup(thread.join, 1)
        host, port = listener.server_address
        try:
            with urllib.request.urlopen(f'http://{host}:{port}/healthz', timeout=5) as response:
                self.assertEqual(json.loads(response.read())['status'], 'ok')
            with urllib.request.urlopen(
                    f'http://{host}:{port}/arena/review?request=probe-4&window=obs-b',
                    timeout=5) as response:
                review = json.loads(response.read())
            self.assertEqual(review['windows'][0]['window'], 'obs-b')
            body = json.dumps({'admission': 'http-admit', 'request': 'probe-4',
                               'window': 'obs-b', 'tick': 4, 'gpu_rows': 3,
                               'operator': 'oncall', 'plan': 'http-split'}).encode()
            request = urllib.request.Request(
                f'http://{host}:{port}/arena/admit', data=body,
                headers={'Content-Type': 'application/json'}, method='POST')
            with urllib.request.urlopen(request, timeout=5) as response:
                decision = json.loads(response.read())
            self.assertEqual(decision['status'], 'admitted')
            with urllib.request.urlopen(
                    f'http://{host}:{port}/arena/admission?request=probe-4&admission=http-admit',
                    timeout=5) as response:
                readback = json.loads(response.read())
            self.assertEqual(readback['admission'], 'http-admit')
        finally:
            listener.shutdown()
            listener.server_close()


class TestRepro(TestCase):
    def test_run_repro_passes_all_checks_in_temp_ledger_dir(self):
        with TemporaryDirectory() as workdir:
            report = run_repro(workdir)
        self.assertTrue(report['all_passed'], report)
        self.assertEqual(report['checks_passed'], report['checks_total'])
        self.assertGreaterEqual(report['checks_total'], 30)
        names = [scenario['name'] for scenario in report['scenarios']]
        self.assertEqual(names, ['review-and-probe4-delivery', 'lease-hold-and-recovery',
                                 'no-arrangement-wait'])

    def test_cli_repro_subcommand_returns_zero_and_reports_success(self):
        with TemporaryDirectory() as workdir:
            output = StringIO()
            with redirect_stdout(output):
                status = main(['repro', '--workdir', workdir])
            self.assertEqual(status, 0)
            report = json.loads(output.getvalue())
            self.assertTrue(report['all_passed'])
            self.assertEqual(report['checks_passed'], report['checks_total'])
