"""Command line for the pagehold workbench and worker API."""
import argparse
import json
import os
import sys
from .bundle import lines
from .exercises import bench, fuzz
from .httpd import server
from .ops import MUTATIONS, QUERIES, import_trace, invoke
from .repro import run_repro
from .scenarios import SAMPLE, demo, read_trace
from .storage import Store


def parser():
    cli = argparse.ArgumentParser(description='Pagehold inference workspace workbench')
    cli.add_argument('--db', default=os.environ.get('PAGEHOLD_DB', 'state/pagehold.sqlite3'))
    commands = cli.add_subparsers(dest='command', required=True)
    normal = commands.add_parser('demo')
    normal.add_argument('--trace', default=SAMPLE)
    load = commands.add_parser('load')
    load.add_argument('trace')
    archive = commands.add_parser('export-capture')
    archive.add_argument('window')
    api = commands.add_parser('serve')
    api.add_argument('--host', default='127.0.0.1')
    api.add_argument('--port', default=20460, type=int)
    call = commands.add_parser('call')
    call.add_argument('operation', choices=sorted(MUTATIONS.keys() | QUERIES.keys()))
    call.add_argument('data', help='JSON object or - to read JSON from stdin')
    perf = commands.add_parser('bench')
    perf.add_argument('--size', type=int, default=4096)
    perf.add_argument('--rounds', type=int, default=3)
    random = commands.add_parser('fuzz')
    random.add_argument('--cases', type=int, default=1000)
    random.add_argument('--seed', type=int, default=1381)
    reproduce = commands.add_parser('repro', help='run the offline obs-a/obs-b and probe-4 acceptance reproduction')
    reproduce.add_argument('--workdir', default=os.environ.get('PAGEHOLD_REPRO_DIR', 'state/repro'))
    return cli


def execute(opts):
    if opts.command == 'bench':
        return bench(opts.size, opts.rounds)
    if opts.command == 'fuzz':
        return fuzz(opts.cases, opts.seed)
    if opts.command == 'repro':
        return run_repro(opts.workdir)
    store = Store(opts.db)
    if opts.command == 'demo':
        return demo(store, opts.trace)
    if opts.command == 'export-capture':
        for line in lines(store, opts.window):
            print(line)
        return None
    if opts.command == 'load':
        return import_trace(store, read_trace(opts.trace))
    if opts.command == 'call':
        payload = json.load(sys.stdin) if opts.data == '-' else json.loads(opts.data)
        return invoke(store, opts.operation, payload)
    with server(store, opts.host, opts.port) as listener:
        listener.serve_forever()
    return None


def main(argv=None):
    opts = parser().parse_args(argv)
    try:
        result = execute(opts)
    except (OSError, ValueError) as err:
        print(json.dumps({'error': str(err)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    if result is not None:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
