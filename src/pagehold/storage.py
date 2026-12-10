"""Local durable record store. Each service call owns one transaction."""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Problem(ValueError):
    """A bad request, incompatible retry, or missing predecessor."""


def key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', value):
        raise Problem('expected a short identifier')
    return value


def integer(value, name, low=0, high=1_000_000):
    if type(value) is not int or not low <= value <= high:
        raise Problem(f'{name} must be an integer from {low} to {high}')
    return value


def object_fields(value, required, optional=()):
    if not isinstance(value, dict) or set(required) - value.keys() or value.keys() - (set(required) | set(optional)):
        raise Problem(f'expected fields {", ".join(required)}')
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Store:
    def __init__(self, file):
        self.file = Path(file)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.session() as tx:
            tx.db.execute('''CREATE TABLE IF NOT EXISTS records (
                kind TEXT NOT NULL, scope TEXT NOT NULL, name TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(kind, scope, name)) WITHOUT ROWID''')

    @contextmanager
    def session(self, write=True):
        db = sqlite3.connect(self.file, timeout=10, isolation_level=None)
        try:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield Records(db)
            db.commit()
        finally:
            db.close()


class Records:
    def __init__(self, db):
        self.db = db

    def find(self, kind, scope, name):
        row = self.db.execute('SELECT body FROM records WHERE kind=? AND scope=? AND name=?',
                              (kind, scope, name)).fetchone()
        return json.loads(row[0]) if row else None

    def require(self, kind, scope, name):
        found = self.find(kind, scope, name)
        if found is None:
            raise Problem(f'unknown {kind} {scope}/{name}')
        return found

    def put(self, kind, scope, name, body):
        text = canonical(body)
        row = self.db.execute('SELECT body FROM records WHERE kind=? AND scope=? AND name=?',
                              (kind, scope, name)).fetchone()
        if row:
            if row[0] != text:
                raise Problem(f'{kind} {scope}/{name} is already recorded with different data')
        else:
            self.db.execute('INSERT INTO records VALUES (?,?,?,?)', (kind, scope, name, text))
        return body

    def scan(self, kind, scope):
        rows = self.db.execute('SELECT body FROM records WHERE kind=? AND scope=? ORDER BY name', (kind, scope))
        return [json.loads(row[0]) for row in rows]
