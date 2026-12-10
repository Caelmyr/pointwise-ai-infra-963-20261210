"""A real raw trace benchmark and randomized equivalence checks of workspace execution."""
import random
import statistics
import time
import tracemalloc
from .compute.projection import evaluate
from .storage import Problem
from .telemetry.meters import calibrated


def bench(size, rounds):
    if not 1 <= size <= 250_000 or not 1 <= rounds <= 10:
        raise Problem('benchmark needs 1..250000 ticks and 1..10 rounds')
    names = ('left', 'right')
    win = {'begin': 0, 'end': size}
    node = {'machine': 'Bench', 'ranks': {k: {'base': 2} for k in names}}
    raw = {'anchors': [{'rank': rank, 'idle': idle} for rank, idle in zip(names, (80, 130))],
           'samples': [{'rank': name, 'tick': t, 'count': base + t%5}
                       for name, base in zip(names, (80, 130)) for t in range(size)]}
    timings = []
    tracemalloc.start()
    try:
        for _ in range(rounds):
            start = time.perf_counter()
            values, counts, _, _ = calibrated(win, node, raw)
            timings.append(time.perf_counter()-start)
            if sum(counts.values()) != 2*size or values[size-1] != 4+2*((size-1)%5):
                raise AssertionError('invalid meter tally')
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    median = statistics.median(timings)
    p95 = sorted(timings)[(95*len(timings)+99)//100-1]
    return {'ticks': size, 'iterations': len(timings), 'rows_per_s': round(2*size/median, 2),
            'p95_ms': round(1e3*p95, 4), 'tracemalloc_peak_bytes': peak}


def fuzz(cases, seed):
    if not 1 <= cases <= 100_000:
        raise Problem('fuzz expects 1..100000 cases')
    rng = random.Random(seed)
    for case in range(cases):
        count = rng.randint(1, 20)
        local = rng.randint(1, count)
        values = [rng.randint(-1000, 1000) for _ in range(count)]
        gain, shift = rng.randint(-11, 11), rng.randint(-120, 120)
        lo, hi = sorted((rng.randint(-500, 500), rng.randint(-500, 500)))
        request = {'values': values, 'model': {'gain': gain, 'bias': shift, 'clamp_low': lo, 'clamp_high': hi}}
        actual = evaluate(request, local, rng.choice((8, 16, 32, 64)))
        reference = [sorted((lo, hi, x*gain+shift))[1] for x in values]
        if actual['values'] != reference or actual['host_copy_bytes'] != 8*(count-local):
            raise AssertionError(f'workspace mismatch at case {case}, seed {seed}')
    return {'seed': seed, 'cases': cases, 'failures': 0}
