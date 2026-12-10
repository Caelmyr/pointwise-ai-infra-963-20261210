from pagehold.storage import Problem
from support import Scene


class TestJournal(Scene):
    def test_device_can_arrive_before_host_row(self):
        self.new_window()
        self.call('fence', window='fresh', rank='east', buffer='T', completed=3, queue='Q')
        coverage = self.call('coverage', window='fresh')
        self.assertEqual(coverage['fence_only'], [('east','T')])
        self.call('host', window='fresh', rank='east', buffer='T', pages=2, enter=0, expected_free=4)
        self.assertEqual(self.call('coverage', window='fresh')['fence_only'], [])

    def test_rank_is_part_of_buffer_identity(self):
        packet = self.call('trace', window='obs-a')
        matches = [row for row in packet['host'] if row['buffer'] == 'tile-u']
        self.assertEqual([(x['rank'],x['pages']) for x in matches], [('east',3),('west',1)])

    def test_lifetime_starting_at_right_edge_is_outside(self):
        with self.assertRaisesRegex(Problem, 'does not touch'):
            self.call('host', window='obs-a', rank='east', buffer='other', pages=1, enter=8, expected_free=9)
        span = self.call('clip-span', window='obs-a', starts=7, ends=9)
        self.assertEqual(span['span_inside'], {'starts':7,'ends':8})
        self.assertEqual(span['outside_ticks'], 1)

    def test_conflicting_sealed_retry_refused(self):
        with self.assertRaisesRegex(Problem, 'different data'):
            self.call('fence', window='obs-a', rank='east', buffer='tile-u', completed=7, queue='stream-0')
        with self.assertRaisesRegex(Problem, 'frozen'):
            self.call('fence', window='obs-a', rank='east', buffer='new', completed=7, queue='stream-0')

    def test_multirow_receive_is_atomic_on_bad_size(self):
        self.new_window()
        first = {'rank':'east','buffer':'A','pages':1,'enter':1,'expected_free':4}
        with self.assertRaisesRegex(Problem, 'buffer pages'):
            self.call('trace-report', window='fresh', report='test', source='host',
                      rows=[first, dict(first,buffer='B',pages=8)])
        self.assertEqual(self.call('trace', window='fresh')['host'], [])
        self.assertEqual(self.call('trace-reports', window='fresh')['reports'], [])

    def test_report_permutation_and_exact_duplicate_are_the_same_retry(self):
        self.new_window()
        first = {'rank':'east','buffer':'A','completed':4,'queue':'Q'}
        rows = [first, dict(first,buffer='B',completed=6)]
        kwargs = {'window':'fresh','report':'r','source':'fence'}
        prior = self.call('trace-report', rows=rows, **kwargs)
        self.call('seal', window='fresh')
        retry = self.call('trace-report', rows=[rows[1],rows[0],rows[0]], **kwargs)
        self.assertEqual(prior, retry)
        self.assertEqual(self.call('fence-queues', window='fresh')['queues'][0]['last'], 6)
