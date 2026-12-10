"""Arena topology and the persistent GPU model reservation."""
from ..storage import Problem, integer, key, object_fields


def rank_item(raw):
    object_fields(raw, ('rank', 'pages', 'base', 'page_bytes'))
    name = key(raw['rank'])
    pages = integer(raw['pages'], 'arena pages', 1, 256)
    base = integer(raw['base'], 'resident model pages', 0, pages)
    page_bytes = integer(raw['page_bytes'], 'page bytes', 8, 65_536)
    if page_bytes & (page_bytes - 1):
        raise Problem('page bytes must be a power of two')
    return {'rank': name, 'pages': pages, 'base': base, 'page_bytes': page_bytes}


def host_item(raw):
    object_fields(raw, ('pages', 'copy_bytes_per_tick'))
    return {
        'pages': integer(raw['pages'], 'host workspace pages', 0, 256),
        'copy_bytes_per_tick': integer(raw['copy_bytes_per_tick'], 'copy bytes per tick', 8, 65_536),
    }


def register(tx, payload):
    object_fields(payload, ('machine', 'ranks', 'host'))
    name = key(payload['machine'])
    if not isinstance(payload['ranks'], list) or not 1 <= len(payload['ranks']) <= 16:
        raise Problem('expected between 1 and 16 GPU ranks')
    entries = [rank_item(row) for row in payload['ranks']]
    ranks = {row['rank']: row for row in entries}
    if len(entries) != len(ranks):
        raise Problem('rank names must be unique')
    if len({item['page_bytes'] for item in entries}) != 1:
        raise Problem('machine ranks must agree on byte size per page')
    machine = {'machine': name, 'ranks': ranks, 'host': host_item(payload['host'])}
    return tx.put('machine', '', name, machine)


def get(tx, machine):
    return tx.require('machine', '', key(machine))


def rank_at(machine, name):
    try:
        return machine['ranks'][key(name)]
    except KeyError as err:
        raise Problem(f'rank {name} not attached to machine {machine["machine"]}') from err


def inventory(tx, payload):
    object_fields(payload, ('machine',))
    machine = get(tx, payload['machine'])
    ranks = []
    for name, rank in sorted(machine['ranks'].items()):
        free = rank['pages'] - rank['base']
        ranks.append({'rank': name, 'reserved_pages': rank['base'], 'movable_pages': free,
                      'movable_bytes': free * rank['page_bytes']})
    return {'machine': machine['machine'], 'ranks': ranks, 'host': machine['host']}
