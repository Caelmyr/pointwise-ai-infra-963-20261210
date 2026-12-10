from pagehold.control.calendar import resident_curve, sliding_peak
from pagehold.storage import Problem
from support import Scene


class TestControl(Scene):
    def test_half_open_host_releases_make_finish_deadline_inclusive(self):
        quote = self.call('quote', request='routine-4',window='obs-a',tick=6,gpu_rows=4)
        self.assertEqual(quote['host_pages'],0)
        self.assertEqual(quote['ready_at'],7)
        with self.assertRaisesRegex(Problem,'dispatch or evidence'):
            self.plan(tick=7)

    def test_plan_refuses_oversized_host_copy_for_job(self):
        self.workorder(max_host_copy=8)
        with self.assertRaisesRegex(Problem,'copy allowance'):
            self.plan(gpu=2,request='other')

    def test_start_before_request_fails_even_when_capture_started(self):
        with self.assertRaisesRegex(Problem, 'launch tick'):
            self.plan(tick=3)
        self.assertEqual(self.call('manual-plans', request='routine-4')['plans'], [])

    def test_window_rank_capacity_is_checked_for_manual_plan(self):
        self.workorder(arrive=1)
        with self.assertRaisesRegex(Problem, 'insufficient GPU'):
            self.plan(tick=1,request='other')

    def test_compare_preserves_two_different_workspace_decisions(self):
        self.plan('Solo',6,4)
        self.plan('Split',4,2)
        rows = self.call('compare-plans',left='Solo',right='Split')['choices']
        self.assertEqual([x['ready_at'] for x in rows],[7,5])
        self.assertEqual([x['host_copy_bytes'] for x in rows],[0,16])
        self.assertEqual(self.call('plan-slack',plan='Split')['buffer_names_at_peak'],['tile-v'])

    def test_duration_peak_catches_transient_end_inside_candidate(self):
        points = [(0,7),(1,2),(2,6),(3,4),(4,1)]
        self.assertEqual(list(sliding_peak(points,3)), [(0,7),(1,6),(2,6)])
        rows = [{'rank':'east','enter':0,'expected_free':2,'pages':3},
                {'rank':'east','enter':2,'expected_free':4,'pages':2}]
        self.assertEqual(list(resident_curve(rows,'east',1,5)), [(1,3),(2,2),(3,2),(4,0)])

    def test_calendar_agrees_with_quote_and_reports_host_idle_span(self):
        query = {'request':'probe-4','window':'obs-b'}
        rows = self.call('host-calendar',gpu_rows=4,**query)['candidates']
        self.assertEqual([item['start'] for item in rows],[4,5,6])
        for row in rows:
            quote = self.call('quote',gpu_rows=4,tick=row['start'],**query)
            self.assertEqual(quote['free_gpu']-4,row['slack_pages'])
        self.assertEqual(self.call('host-idle', **query)['host_claimed_idle'], [{'starts':6,'ends':7}])
