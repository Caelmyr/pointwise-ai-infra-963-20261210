"""Manual worker launch and immutable execution/output proof."""
import hashlib
from ..control import get_plan
from ..journal import get_window
from ..memory import WORD, packet_regions
from ..storage import Problem, fingerprint, key, object_fields
from ..topology import get_machine, rank_at, get_request
from . import projection


def run(tx, payload):
    object_fields(payload, ('run', 'plan', 'worker'))
    run_id, worker = key(payload['run']), key(payload['worker'])
    plan = get_plan(tx, payload['plan'])
    old = tx.find('run', '', run_id)
    if old is not None:
        if old['plan'] != plan['plan'] or old['worker'] != worker:
            raise Problem('run identifier belongs to another dispatch')
        return old
    request = get_request(tx, plan['request'])
    node = get_machine(tx, plan['machine'])
    rank = rank_at(node, plan['rank'])
    quote = plan['quote']
    if quote['layout']['gpu'] > quote['free_gpu']:
        raise Problem('manual workspace does not fit recorded headroom')
    # Physical-page gate across the reconciled capture evidence and live
    # bypass leases.  This is the last boundary before a run exists: no entry
    # may produce a successful run that exceeds the fixed rank's pages.  The
    # review/admission layer persists held/waiting replies before this point.
    from ..admission.timeline import build_view, check_arrangement
    window = get_window(tx, plan['window'])
    arena = build_view(tx, request, node, rank, window)
    gated = {'tick': quote['start'], 'gpu_rows': quote['layout']['gpu'],
             'host_rows': quote['layout']['host'],
             'copy_bytes': quote['layout']['host_copy_bytes'],
             'copy_ticks': quote['layout']['ticks'], 'ready_at': quote['ready_at']}
    capacity = check_arrangement(arena, gated, include_leases=True)
    if not capacity['fits']:
        overflow = next(row for row in capacity['per_tick'] if not row['fits'])
        raise Problem(
            f"plan {plan['plan']} exceeds physical pages on rank {plan['rank']} at tick "
            f"{overflow['tick']}: required {overflow['required_total_pages']} > "
            f"{overflow['physical_pages']} (resident base {overflow['resident_base_pages']} + "
            f"GPU workspace {overflow['gpu_workspace_pages']} + capture buffers "
            f"{overflow['window_buffer_pages']} + live leases {overflow['live_lease_pages']}); "
            'use review/admission to choose a compliant split or wait')
    operation = projection.evaluate(request, quote['layout']['gpu'], rank['page_bytes'])
    result = {'run': run_id, 'plan': plan['plan'], 'request': request['request'],
              'rank': plan['rank'], 'worker': worker, 'start': quote['start'], 'ready_at': quote['ready_at'],
              'input_sha256': request['input_sha256'], 'plan_sha256': plan['plan_sha256'], **operation}
    result['result_sha256'] = fingerprint(result)
    return tx.put('run', '', run_id, result)


def get(tx, name):
    return tx.require('run', '', key(name))


def show(tx, payload):
    object_fields(payload, ('run',))
    return get(tx, payload['run'])


def audit(tx, payload):
    result = show(tx, payload)
    wire = [{'origin': pkt['origin'], 'offset': pkt['offset'], 'rows': pkt['rows'],
             'sha256': hashlib.sha256(bytes.fromhex(pkt['wire'])).hexdigest()}
            for pkt in result['packets']]
    return {'run': result['run'], 'input_sha256': result['input_sha256'],
            'result_sha256': result['result_sha256'], 'wire': wire}


def compare(tx, payload):
    object_fields(payload, ('left', 'right'))
    primary, alternate = get(tx, payload['left']), get(tx, payload['right'])
    if primary['input_sha256'] != alternate['input_sha256'] or primary['request'] != alternate['request']:
        raise Problem('only runs of the same workload can be compared')
    stats = ('gpu_rows', 'host_copy_bytes', 'start', 'ready_at')
    return {'request': primary['request'], 'equal_outputs': primary['values'] == alternate['values'],
            'runs': [dict(run=row['run'], **{field: row[field] for field in stats})
                     for row in (primary, alternate)]}


def workspace(tx, payload):
    object_fields(payload, ('run',))
    result = get(tx, payload['run'])
    plan = get_plan(tx, result['plan'])
    node = get_machine(tx, plan['machine'])
    rank = rank_at(node, result['rank'])
    groups = packet_regions(WORD.size, rank['page_bytes'], result['gpu_rows'],
                            len(result['values'])-result['gpu_rows'])
    return {'run': result['run'], 'rank': rank['rank'], 'regions': groups}


def validate_identity(result):
    report = {key: value for key, value in result.items() if key != 'result_sha256'}
    if fingerprint(report) != result['result_sha256']:
        raise Problem('worker result changed after execution')
