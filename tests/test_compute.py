from pagehold.compute.projection import activate, join, validate_packets
from pagehold.memory.buffers import WORD
from pagehold.storage import Problem
from support import Scene


class TestCompute(Scene):
    def test_mixed_dispatch_wires_preserve_logical_order(self):
        self.plan(gpu=2)
        record = self.launch()
        self.assertEqual(record['values'],[7,13,25,49])
        self.assertEqual(record['host_copy_bytes'],16)
        packets = record['packets']
        self.assertEqual([(pkt['origin'],pkt['offset'],pkt['rows']) for pkt in packets],
                         [('gpu',0,2),('host',2,2)])
        self.assertEqual(WORD.iter_unpack(bytes.fromhex(packets[1]['wire'])).__next__(),(25,))

    def test_two_workspace_shapes_produce_equal_values_and_different_receipts(self):
        self.plan('A',tick=6,gpu=4)
        self.plan('B',tick=4,gpu=2)
        self.launch('A','A')
        self.launch('B','B')
        proof = self.call('compare-runs',left='A',right='B')
        self.assertTrue(proof['equal_outputs'])
        self.assertEqual([(row['ready_at'],row['host_copy_bytes']) for row in proof['runs']],[(7,0),(5,16)])

    def test_model_clamps_both_tails_in_signed_domain(self):
        model = dict(gain=-3,bias=2,clamp_low=-8,clamp_high=12)
        self.assertEqual([activate(value,model) for value in (-8,1,12)],[12,-1,-8])

    def test_join_rejects_overlapping_and_missing_offsets(self):
        word = WORD.pack(17)
        with self.assertRaisesRegex(Problem, 'overlap'):
            join(2,[(0,word),(0,word)])
        with self.assertRaisesRegex(Problem, 'missing'):
            join(2,[(1,word)])
        with self.assertRaisesRegex(Problem, 'partial word'):
            join(1,[(0,word[:-1])])

    def test_workspace_reports_reserved_pages_separate_from_copy_wire(self):
        self.plan(gpu=2)
        self.launch()
        regions = self.call('workspace',run='Run')['regions']
        self.assertEqual([(r['region'],r['reserved_bytes'],r['wire_bytes']) for r in regions],
                         [('gpu',32,16),('host',32,16)])
        self.assertEqual(len(self.call('wire-proof',run='Run')['wire'][0]['sha256']),64)

    def test_worker_retry_is_stable_and_conflicts_do_not_replace_output(self):
        self.plan()
        a = self.launch()
        self.assertEqual(self.launch(),a)
        with self.assertRaisesRegex(Problem, 'another dispatch'):
            self.launch(worker='Other')
        self.assertEqual(self.call('run',run='Run'),a)

    def test_packet_validation_rejects_host_claim_with_local_wire_header(self):
        self.plan(gpu=2)
        packets = self.launch()['packets']
        packets[0]['origin'] = 'host'
        with self.assertRaisesRegex(Problem,'workspace routing'):
            validate_packets(packets,4)

    def test_non_multiple_tail_uses_one_word_per_actual_element(self):
        self.workorder(values=[2,4,8,16,32])
        self.plan(gpu=3,request='other')
        result = self.launch()
        self.assertEqual([pkt['rows'] for pkt in result['packets']],[3,2])
        self.assertEqual(result['values'],[7,13,25,49,97])
        self.assertEqual(result['host_copy_bytes'],16)
