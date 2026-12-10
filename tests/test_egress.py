from pagehold.storage import Problem, Store
from support import Scene


class TestEgress(Scene):
    def setUp(self):
        super().setUp()
        self.plan(gpu=2)
        self.launch()
        self.ref = {'request':'routine-4','delivery':'Out'}
        self.link = self.call('publish',run='Run',**self.ref)

    def read_out(self, at=5, client='caller', **more):
        return self.call('pull',at=at,consumer=client,**self.ref,**more)

    def test_consumer_cannot_read_before_ready(self):
        with self.assertRaisesRegex(Problem, 'not ready'):
            self.read_out(4)
        with self.assertRaisesRegex(Problem, 'unknown receipt'):
            self.call('receipt',consumer='caller',**self.ref)

    def test_publisher_cannot_splice_other_request_with_same_model_and_values(self):
        with self.assertRaisesRegex(Problem, 'another request'):
            self.call('publish',request='probe-4',delivery='Other',run='Run')
        other = self.call('deliveries',request='probe-4')
        self.assertEqual(other['deliveries'],[])

    def test_receipt_readback_survives_new_connection(self):
        act = self.read_out()
        self.store = Store(self.location)
        actual = self.call('receipt',consumer='caller',**self.ref)
        self.assertEqual(actual,act)
        self.assertEqual(self.read_out(7),act)
        self.assertEqual(self.call('verify-receipt',consumer='caller',**self.ref)['verified_rows'],4)

    def test_consume_validates_requested_payload_digest(self):
        with self.assertRaisesRegex(Problem, 'different payload'):
            self.read_out(expected_sha256='wrong')
        accepted = self.read_out(expected_sha256=self.link['payload_sha256'])
        self.assertEqual(accepted['host_copy_bytes'],16)
        self.assertEqual(accepted['values'],[7,13,25,49])

    def test_ack_binds_client_to_actual_receipt(self):
        actual = self.read_out()
        fields = dict(self.ref,consumer='caller',at=5)
        with self.assertRaisesRegex(Problem, 'actually read'):
            self.call('ack', receipt_sha256='unrelated',**fields)
        unacked = self.call('acks',request='routine-4')['unacknowledged']
        self.assertEqual(unacked,[{'consumer':'caller','delivery':'Out'}])
        ack = self.call('ack', receipt_sha256=actual['receipt_sha256'],**fields)
        self.assertEqual(ack['result_rows'],4)
        self.assertEqual(self.call('ack-proof',request='routine-4',consumer='caller'),ack)

    def test_transfer_tally_counts_delivery_once_for_two_callers(self):
        for name in ('a','b'):
            receipt = self.read_out(6,name)
            self.call('ack',at=7,consumer=name,receipt_sha256=receipt['receipt_sha256'],**self.ref)
        stats = self.call('service-report',request='routine-4')
        self.assertEqual([p['ack_latency'] for p in stats['clients']],[1,1])
        self.assertEqual(stats['total_accepted_transfer'],16)
        counts = self.call('receipt-totals',request='routine-4')
        self.assertEqual((counts['consumer_count'],counts['receipt_count'],counts['different_deliveries']),(2,2,1))
