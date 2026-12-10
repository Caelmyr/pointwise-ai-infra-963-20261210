from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from pagehold.ops import import_trace, invoke
from pagehold.scenarios import SAMPLE, read_trace
from pagehold.storage import Store


class Scene(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.location = Path(temp.name)/'state.db'
        self.store = Store(self.location)
        import_trace(self.store, read_trace(SAMPLE))

    def call(self, verb, **payload):
        return invoke(self.store, verb, payload)

    def plan(self, name='P', tick=4, gpu=4, request='routine-4', window='obs-a'):
        return self.call('plan', plan=name, tick=tick, gpu_rows=gpu, request=request,
                         window=window, operator='op')

    def launch(self, name='Run', plan='P', worker='W'):
        return self.call('launch', run=name, plan=plan, worker=worker)

    def lease(self, name='Side', start=4, end=8, pages=3, rank='east', owner='profiler'):
        return self.call('outside-lease', machine='station-7', rank=rank, lease=name,
                         owner=owner, pages=pages, starts=start, ends=end)

    def new_window(self, key='fresh', begin=0, end=8):
        return self.call('window', machine='station-7', window=key, begin=begin, end=end)

    def workorder(self, **edits):
        template = self.call('job', request='routine-4')
        template.pop('input_sha256')
        return self.call('request', **dict(template, request='other', **edits))
