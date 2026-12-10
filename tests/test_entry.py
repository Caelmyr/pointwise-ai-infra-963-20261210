import io
import json
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from pagehold.__main__ import main
from pagehold.httpd import payload_from_query
from pagehold.ops import import_trace
from pagehold.scenarios import demo, read_trace
from pagehold.storage import Problem
from support import Scene


class TestEntry(Scene):
    def test_normal_cli_walks_receipt_and_ack_chain(self):
        text = io.StringIO()
        with redirect_stdout(text):
            status = main(['--db',str(self.location),'demo'])
        self.assertEqual(status,0)
        result = json.loads(text.getvalue())
        self.assertEqual(result['receipt']['values'],[7,13,25,49])
        self.assertEqual(result['ack']['receipt_sha256'],result['receipt']['receipt_sha256'])
        self.assertTrue(result['dashboard_fields_match'])

    def test_demo_retry_is_repeatable_after_later_query(self):
        original = demo(self.store)
        again = demo(self.store)
        self.assertEqual(original,again)
        self.assertEqual(self.call('receipt-totals',request='routine-4')['receipt_count'],1)

    def test_invalid_operation_rolls_back_preceding_trace_writes(self):
        name = 'RolledBack'
        window = dict(window=name,machine='station-7',begin=0,end=8)
        records = [('window',window),('publish',{})]
        with self.assertRaisesRegex(Problem, 'cannot be imported'):
            import_trace(self.store,records)
        with self.assertRaisesRegex(Problem, 'unknown window'):
            self.call('interval',window=name)

    def test_trace_errors_include_original_line_number(self):
        path = Path(self.location).with_suffix('.jsonl')
        path.write_text('\n{"op":"window", "body":{}}\n[]\n')
        result = read_trace(path)
        self.assertEqual(next(result),('window',{}))
        with self.assertRaisesRegex(Problem, 'trace row 3'):
            next(result)

    def test_parse_http_query_uses_typed_ticks_and_rejects_repeated_key(self):
        self.assertEqual(payload_from_query('tick=6&rank=east'),{'tick':6,'rank':'east'})
        with self.assertRaisesRegex(Problem, 'exactly one'):
            payload_from_query('tick=5&tick=6')
        with self.assertRaisesRegex(Problem, 'must be an integer'):
            payload_from_query('starts=later')

    def test_cli_error_is_structured_and_nonzero(self):
        err = io.StringIO()
        with redirect_stderr(err):
            status = main(['--db',str(self.location),'call','receipt','{"request":"none"}'])
        self.assertEqual(status,2)
        self.assertIn('expected fields',json.loads(err.getvalue())['error'])

    def test_cli_export_round_trip_reconstructs_frozen_capture(self):
        text = io.StringIO()
        with redirect_stdout(text):
            status = main(['--db',str(self.location),'export-capture','obs-b'])
        self.assertEqual(status,0)
        export = Path(self.location).with_suffix('.jsonl')
        export.write_text(text.getvalue())
        audit = self.call('raw-capture',window='obs-b')
        from pagehold.storage import Store
        self.store = Store(Path(self.location).with_name('export-check.db'))
        replay = import_trace(self.store,read_trace(export))
        self.assertEqual(replay['sealed'],['obs-b'])
        self.assertEqual(self.call('raw-capture',window='obs-b'),audit)
        with self.assertRaisesRegex(Problem, 'unknown request'):
            self.call('job',request='probe-4')

    def test_export_rejects_drift_from_sealed_manifest(self):
        with self.store.session() as tx:
            tx.db.execute('DELETE FROM records WHERE kind=? AND scope=? AND name=?',
                          ('sample','obs-b','east/0000000'))
        text, errs = io.StringIO(), io.StringIO()
        with redirect_stdout(text), redirect_stderr(errs):
            status = main(['--db',str(self.location),'export-capture','obs-b'])
        self.assertEqual(text.getvalue(),'')
        self.assertEqual(status,2)
        self.assertIn('sealed samples differs',json.loads(errs.getvalue())['error'])
