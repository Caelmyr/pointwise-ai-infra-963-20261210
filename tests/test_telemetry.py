from pagehold.storage import Problem
from support import Scene


class TestTelemetry(Scene):
    def test_pooled_dashboard_hides_rank_time_difference(self):
        a = self.call('dashboard', window='obs-a')
        b = self.call('dashboard', window='obs-b')
        fields = ('pooled','rank_peaks','rank_end','covered_page_ticks')
        self.assertEqual([a[x] for x in fields], [b[x] for x in fields])
        self.assertEqual(a['covered_page_ticks'],72)
        one = self.call('meter', window='obs-a', rank='east')
        two = self.call('meter', window='obs-b', rank='east')
        self.assertNotEqual(one['samples'], two['samples'])

    def test_missing_ticks_are_not_filled_in_pooled_totals(self):
        self.new_window()
        self.call('anchor', window='fresh', rank='east', idle=90, probe='manual')
        self.call('sample', window='fresh', rank='east', tick=2, count=92)
        data = self.call('dashboard', window='fresh')
        self.assertEqual(data['complete_ticks'], 0)
        self.assertEqual(data['rank_peaks']['east'], 4)
        self.assertEqual(data['rank_end'], {})

    def test_leading_and_trailing_marker_holes_are_reported(self):
        self.new_window(begin=1,end=5)
        self.call('anchor', window='fresh', rank='east', idle=40, probe='ref')
        self.call('sample', window='fresh', rank='east', tick=2, count=40)
        status = self.call('meter-status', window='fresh', rank='east')['ranks'][0]
        self.assertEqual(status['gaps'], [{'begin':1,'end':2},{'begin':3,'end':5}])
        self.assertEqual(status['idle_probe'], 'ref')

    def test_anchor_conversion_keeps_device_size_and_reports_impossible_reading(self):
        self.new_window()
        self.call('anchor', window='fresh', rank='west', idle=50, probe='cal')
        self.call('sample', window='fresh', rank='west', tick=0, count=59)
        status = self.call('meter-status', window='fresh', rank='west')['ranks'][0]
        self.assertEqual(status['out_of_range'], [{'tick':0,'corrected_pages':11}])

    def test_seal_freezes_raw_meter_retry_digest(self):
        cap = self.call('manifest', window='obs-a')
        self.call('sample', window='obs-a', rank='east', tick=0, count=44)
        raw = self.call('raw-capture', window='obs-a')
        self.assertEqual(len(raw['meters']), cap['sources']['samples']['rows'])
        self.assertEqual(raw['capture']['evidence_sha256'], cap['evidence_sha256'])
        with self.assertRaisesRegex(Problem, 'different data'):
            self.call('sample', window='obs-a', rank='east', tick=0, count=45)

    def test_compare_sources_distinguishes_sampler_and_unchanged_host(self):
        summary = self.call('capture-sources',left='obs-a',right='obs-b')
        status = {row['source']: row for row in summary['sources']}
        self.assertTrue(status['host']['same_raw_records'])
        self.assertTrue(status['anchors']['same_raw_records'])
        self.assertFalse(status['fences']['same_raw_records'])
        self.assertFalse(status['samples']['same_raw_records'])
