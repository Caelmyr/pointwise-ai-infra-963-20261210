"""Integer activation kernel, region-local scheduling, and wire row assembly."""
from dataclasses import dataclass
from ..memory import Workspace, decode_words
from ..storage import Problem, integer, object_fields


@dataclass(frozen=True)
class WorkSegment:
    origin: str
    offset: int
    count: int

    @property
    def stop(self):
        return self.offset + self.count


def segments(size, gpu_count):
    gpu_count = integer(gpu_count, 'GPU kernel rows', 1, size)
    result = [WorkSegment('gpu', 0, gpu_count)]
    if gpu_count < size:
        result.append(WorkSegment('host', gpu_count, size-gpu_count))
    return result


def activate(value, model):
    raw = value*model['gain'] + model['bias']
    return min(model['clamp_high'], max(model['clamp_low'], raw))


def launch_segment(segment, vector, model, region):
    for slot, pos in enumerate(range(segment.offset, segment.stop)):
        region.write_word(slot, activate(vector[pos], model))


def join(size, packets):
    words = [None] * size
    for offset, data in packets:
        decoded = decode_words(data)
        if not 0 <= offset < size or not decoded or offset + len(decoded) > size:
            raise Problem('kernel packet lies outside output vector')
        for i, value in enumerate(decoded, offset):
            if words[i] is not None:
                raise Problem('kernel packets overlap')
            words[i] = value
    if None in words:
        raise Problem('kernel packets leave a missing output row')
    return words


def evaluate(request, gpu_count, page_bytes):
    layout = segments(len(request['values']), gpu_count)
    packets = []
    evidence = []
    with Workspace(gpu_count, len(request['values'])-gpu_count, page_bytes) as memory:
        for segment in layout:
            region = memory.gpu if segment.origin == 'gpu' else memory.host
            launch_segment(segment, request['values'], request['model'], region)
        for segment in layout:
            read = memory.download if segment.origin == 'gpu' else memory.transfer_return
            wire = b''.join(read(slot) for slot in range(segment.count))
            packets.append((segment.offset, wire))
            evidence.append({'origin': segment.origin, 'offset': segment.offset,
                             'rows': segment.count, 'wire': wire.hex()})
        actual_host_bytes = memory.copied
    return {'values': join(len(request['values']), packets), 'packets': evidence,
            'gpu_rows': gpu_count, 'host_copy_bytes': actual_host_bytes}


def validate_packets(raw, size):
    packet_fields = ('origin', 'offset', 'rows', 'wire')
    if not isinstance(raw, list) or not 1 <= len(raw) <= 2:
        raise Problem('expected one local packet and at most one host packet')
    data = []
    expected_origin = iter(('gpu', 'host'))
    next_offset = 0
    for item in raw:
        object_fields(item, packet_fields)
        integer(item['offset'], 'packet offset', 0, size-1)
    for item in sorted(raw, key=lambda row: row['offset']):
        origin = next(expected_origin)
        if item['origin'] != origin:
            raise Problem('packet order does not match workspace routing')
        offset = integer(item['offset'], 'packet offset', 0, size-1)
        if offset != next_offset:
            raise Problem('packet origins leave a hole or overlap')
        count = integer(item['rows'], 'packet rows', 1, size-offset)
        try:
            wire = bytes.fromhex(item['wire'])
        except (TypeError, ValueError) as err:
            raise Problem('invalid packet wire encoding') from err
        if len(wire) != 8*count:
            raise Problem('incorrect packet payload length')
        data.append((origin, offset, wire))
        next_offset += count
    if next_offset != size:
        raise Problem('missing tail of kernel output')
    return data
