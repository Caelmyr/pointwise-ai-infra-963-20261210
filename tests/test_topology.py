from pagehold.storage import Problem
from support import Scene


class TestTopology(Scene):
    def test_resident_model_reduces_movable_arena(self):
        inventory = self.call('inventory', machine='station-7')
        self.assertEqual(inventory['ranks'][0], {'rank':'east', 'reserved_pages':2,
                                                'movable_pages':6, 'movable_bytes':96})
        self.assertEqual(inventory['host']['pages'], 2)

    def test_rank_geometry_has_independent_constraints(self):
        base = {'rank':'local', 'pages':4, 'base':2, 'page_bytes':16}
        with self.assertRaisesRegex(Problem, 'power of two'):
            self.call('machine', machine='new', ranks=[dict(base, page_bytes=24)],
                      host={'pages':0, 'copy_bytes_per_tick':8})
        with self.assertRaisesRegex(Problem, 'agree'):
            self.call('machine', machine='new', ranks=[base, dict(base, rank='other', page_bytes=32)],
                      host={'pages':0, 'copy_bytes_per_tick':8})

    def test_bools_are_not_integer_features(self):
        with self.assertRaisesRegex(Problem, 'feature'):
            self.workorder(values=[False, 3])

    def test_job_input_digest_breaks_on_model_edit(self):
        baseline = self.call('job', request='routine-4')
        changed = self.workorder(model=dict(baseline['model'], bias=2))
        assert changed['values'] == baseline['values']
        self.assertNotEqual(changed['input_sha256'], baseline['input_sha256'])

    def test_copy_allowance_removes_spilling_layout(self):
        self.workorder(max_host_copy=7)
        support = self.call('layouts', request='other')
        self.assertEqual(support['total_layouts'], 1)
        self.assertEqual(support['layouts'][0]['gpu_rows'], 4)
        self.assertFalse(self.call('layout-bytes', request='other', gpu_rows=3)['eligible_on_empty_machine'])

    def test_negative_gain_sets_both_output_bounds(self):
        self.workorder(values=[-4,2,6], model={'gain':-3,'bias':2,'clamp_low':-9,'clamp_high':10})
        data = self.call('output-envelope', request='other')
        self.assertEqual((data['smallest_value'],data['largest_value'],data['output_bytes']), (-9,10,24))

    def test_creation_rejects_unattached_rank(self):
        with self.assertRaisesRegex(Problem, 'not attached'):
            self.workorder(rank='unused')
