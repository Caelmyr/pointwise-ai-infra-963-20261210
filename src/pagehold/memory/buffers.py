"""Simulated page buffers with separate GPU and pinned-host ownership."""
from struct import Struct
from ..storage import Problem, integer

WORD = Struct('<q')


class Pages:
    def __init__(self, region, limit, page_bytes):
        self.region = region
        self.limit = limit
        self.page_bytes = page_bytes
        self.storage = {}

    def reserve(self, slot):
        integer(slot, 'workspace slot', 0, self.limit-1)
        if slot in self.storage:
            raise Problem(f'{self.region} workspace slot {slot} already in use')
        self.storage[slot] = bytearray(self.page_bytes)

    def write(self, slot, raw):
        if slot not in self.storage:
            raise Problem(f'slot {slot} is not reserved in {self.region}')
        if not isinstance(raw, bytes) or len(raw) != WORD.size:
            raise Problem('each kernel slot stores exactly one signed word')
        self.storage[slot][:WORD.size] = raw

    def write_word(self, slot, value):
        self.write(slot, WORD.pack(integer(value, 'workspace value', -2**63, 2**63-1)))

    def read(self, slot):
        if slot not in self.storage:
            raise Problem(f'slot {slot} is not reserved in {self.region}')
        return bytes(self.storage[slot][:WORD.size])

    def clear(self):
        for page in self.storage.values():
            page[:] = b'\x00' * len(page)
        self.storage.clear()


class Workspace:
    def __init__(self, gpu_rows, host_rows, page_bytes):
        self.gpu = Pages('gpu', gpu_rows, page_bytes)
        self.host = Pages('host', host_rows, page_bytes)
        self.copied = 0

    def __enter__(self):
        for region in (self.gpu, self.host):
            for slot in range(region.limit):
                region.reserve(slot)
        return self

    def __exit__(self, *error):
        self.host.clear()
        self.gpu.clear()

    def download(self, slot):
        return self.gpu.read(slot)

    def transfer_return(self, slot):
        wire = self.host.read(slot)
        self.copied += len(wire)
        return wire


def decode_words(data):
    if len(data) % WORD.size:
        raise Problem('result packet has a partial word')
    return [value for (value,) in WORD.iter_unpack(data)]


def packet_regions(byte_size, page_size, gpu_rows, host_rows):
    if byte_size != WORD.size:
        raise Problem('only the inference signed word wire is supported')
    page_size = integer(page_size, 'bytes per page', WORD.size, 65_536)
    gpu_rows = integer(gpu_rows, 'GPU scratch rows', 1, 128)
    host_rows = integer(host_rows, 'host scratch rows', 0, 128-gpu_rows)
    rows = []
    for name, amount in (('gpu', gpu_rows), ('host', host_rows)):
        rows.append({'region': name, 'pages': amount, 'reserved_bytes': page_size*amount,
                     'wire_bytes': byte_size*amount, 'padding_bytes': (page_size-byte_size)*amount})
    return rows
