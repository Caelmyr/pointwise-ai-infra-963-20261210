"""Route the CLI and loopback HTTP through the same durable operations."""
from .admission.review import capacity_view as admission_capacity_view
from .admission.review import review as admission_review
from .admission.service import admit as admission_admit
from .admission.service import launch_plan as admission_launch
from .admission.service import list_for as admission_list_for
from .admission.service import request_status as admission_request_status
from .admission.service import show as admission_show
from .compute import execution
from .control import calendar, estimates, manual
from .egress import acks, delivery, readback
from .journal import batch, intake, timings
from .memory import foreign
from .storage import Problem
from .telemetry import captures, meters, reports
from .topology import eligibility, machine, workorders

MUTATIONS = {
    'machine': machine.register, 'request': workorders.create, 'window': timings.create,
    'host': intake.host, 'fence': intake.fence, 'anchor': meters.anchor, 'sample': meters.observe,
    'seal': captures.freeze, 'plan': manual.submit, 'outside-lease': foreign.add,
    'retire-lease': foreign.close, 'launch': execution.run, 'publish': delivery.issue,
    'pull': readback.pull, 'ack': acks.accept, 'trace-report': batch.receive,
    'admit': admission_admit, 'admission-launch': admission_launch,
}

QUERIES = {
    'inventory': machine.inventory, 'job': workorders.show, 'job-limits': workorders.limits,
    'interval': timings.describe, 'trace': intake.trace, 'coverage': intake.coverage,
    'meter': meters.series, 'dashboard': meters.dashboard, 'manifest': captures.describe,
    'raw-capture': captures.export, 'quote': estimates.inspect, 'manual-plan': manual.show,
    'manual-plans': manual.list_for, 'plan-slack': manual.explain, 'live-arena': foreign.show,
    'run': execution.show, 'wire-proof': execution.audit, 'delivery': delivery.show,
    'deliveries': delivery.listing, 'receipt': readback.show, 'verify-receipt': readback.verify,
    'receipt-totals': readback.totals, 'acks': acks.list_for, 'ack-proof': acks.get,
    'layouts': eligibility.show, 'output-envelope': eligibility.output_envelope,
    'trace-reports': batch.report_list, 'fence-queues': batch.queue_histogram,
    'meter-status': reports.inspect, 'meter-slice': reports.slice_counts,
    'host-calendar': calendar.windows, 'compare-plans': manual.compare,
    'lease-owner': foreign.owner_report, 'compare-runs': execution.compare, 'workspace': execution.workspace,
    'capture-sources': captures.compare_sources, 'clip-span': timings.describe_span,
    'layout-bytes': eligibility.layout_bytes, 'host-idle': calendar.idle_spans,
    'outside-at': foreign.seen_at, 'service-report': acks.service_report,
    'review': admission_review, 'capacity-view': admission_capacity_view,
    'admission': admission_show, 'admissions': admission_list_for,
    'request-status': admission_request_status,
}


def invoke(store, command, payload, mode=None):
    if command in QUERIES and mode != 'write':
        with store.session(write=False) as tx:
            return QUERIES[command](tx, payload)
    if command in MUTATIONS and mode != 'read':
        with store.session() as tx:
            return MUTATIONS[command](tx, payload)
    raise Problem(f'unknown operation for this entry point: {command}')


def import_trace(store, records):
    sources = {'machine', 'request', 'window', 'host', 'fence', 'anchor', 'sample', 'seal'}
    with store.session() as tx:
        received = []
        for number, (verb, payload) in enumerate(records, 1):
            if verb not in sources:
                raise Problem(f'line {number}: {verb} cannot be imported as trace evidence')
            try:
                received.append(MUTATIONS[verb](tx, payload))
            except Problem as error:
                raise Problem(f'line {number}: {error}') from error
        return {'imported': len(received), 'sealed': [row['window'] for row in received if 'sources' in row]}
