from pagehold.memory.buffers import Pages, Workspace, decode_words
from pagehold.storage import Problem
from support import Scene


class TestMemory(Scene):
    def test_live_leases_use_half_open_endpoints(self):
        self.lease()
        data = {'machine':'station-7','rank':'east'}
        expected = [(3,0),(4,3),(7,3),(8,0)]
        for t, count in expected:
            self.assertEqual(self.call('outside-at',tick=t,**data)['outside_pages'],count)
        self.assertEqual(self.call('outside-at',tick=4,machine='station-7',rank='west')['outside_pages'],0)

    def test_overlap_reservations_respect_static_model_headroom(self):
        self.lease('first', pages=4)
        self.lease('later', start=8, end=10, pages=6)
        with self.assertRaisesRegex(Problem, 'physical GPU pages'):
            self.lease('overlap', start=7, end=8, pages=3)
        journal = self.call('live-arena',machine='station-7',rank='east',starts=7,ends=10)
        self.assertEqual([x['lease'] for x in journal['leases']],['first','later'])
        self.assertEqual(journal['peak'],6)

    def test_retirement_requires_owner_and_reduces_live_pressure_only(self):
        self.lease()
        kwargs = dict(machine='station-7',lease='Side',ends=5)
        with self.assertRaisesRegex(Problem, 'owner'):
            self.call('retire-lease',owner='different',**kwargs)
        self.call('retire-lease',owner='profiler',**kwargs)
        self.assertEqual(self.call('outside-at',machine='station-7',rank='east',tick=5)['outside_pages'],0)
        saved = self.lease()
        self.assertEqual(saved['ends'],8)

    def test_owner_page_ticks_count_overlap_within_queried_span(self):
        self.lease('a',start=2,end=5,pages=2)
        self.lease('b',start=4,end=8,pages=1)
        self.lease('excluded',start=4,end=8,pages=2,owner='another')
        row = self.call('lease-owner',machine='station-7',rank='east',owner='profiler',starts=3,ends=7)
        self.assertEqual((row['peak'],row['page_ticks'],row['leases']),(3,7,['a','b']))

    def test_transfer_reads_actual_host_word_and_counts_only_word(self):
        with Workspace(1,1,64) as work:
            work.gpu.write_word(0,13)
            work.host.write_word(0,-5)
            self.assertEqual(decode_words(work.download(0)),[13])
            self.assertEqual(decode_words(work.transfer_return(0)),[-5])
            self.assertEqual(work.copied,8)
        self.assertEqual(work.host.storage,{})
        self.assertEqual(work.gpu.storage,{})

    def test_each_slot_reserved_at_most_once_and_size_is_owned(self):
        page = Pages('gpu',1,16)
        with self.assertRaisesRegex(Problem, 'not reserved'):
            page.read(0)
        page.reserve(0)
        with self.assertRaisesRegex(Problem, 'already in use'):
            page.reserve(0)
        with self.assertRaisesRegex(Problem, 'signed word'):
            page.write(0,b'bad')
        self.assertEqual(len(page.storage[0]),16)
        self.assertEqual(len(page.read(0)),8)
