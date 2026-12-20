"""SQLite run and event storage, including the explicit export gate."""

import hashlib
import hmac
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from runner.docker_runner import Check, DockerRunner
from runner.fixture import fixture_fingerprint, load_fixture
from runner.verdict import approval_digest


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class Conflict(ValueError):
    pass


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL,
                    request_hash TEXT NOT NULL, fixture_id TEXT NOT NULL,
                    report TEXT NOT NULL, candidate_diff TEXT NOT NULL, revision TEXT NOT NULL,
                    state TEXT NOT NULL, reason TEXT, verdict TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                    phase TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id)
                );
            ''')
            for row in db.execute("SELECT id FROM runs WHERE state IN ('received', 'verification')"):
                self.set_state(db, row['id'], 'incomplete', 'Worker interrupted by server restart')

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def event(db, run_id, phase, data):
        db.execute('INSERT INTO events (run_id, phase, data, created_at) VALUES (?, ?, ?, ?)',
                   (run_id, phase, json.dumps(data), timestamp()))

    def set_state(self, db, run_id, state, reason=None):
        db.execute('UPDATE runs SET state=?, reason=?, updated_at=? WHERE id=?',
                   (state, reason, timestamp(), run_id))
        self.event(db, run_id, state, {'reason': reason})

    def create(self, key, fixture, report, diff):
        request_hash = hashlib.sha256(json.dumps([fixture['id'], report, diff]).encode()).hexdigest()
        with self.transaction() as db:
            row = db.execute('SELECT id, request_hash FROM runs WHERE idempotency_key=?', (key,)).fetchone()
            if row:
                if row['request_hash'] != request_hash:
                    raise Conflict('Idempotency key already used for a different request')
                return row['id'], False
            run_id = str(uuid.uuid4())
            now = timestamp()
            db.execute('''INSERT INTO runs (id, idempotency_key, request_hash, fixture_id, report,
                          candidate_diff, revision, state, created_at, updated_at)
                          VALUES (?, ?, ?, ?, ?, ?, ?, 'received', ?, ?)''',
                       (run_id, key, request_hash, fixture['id'], report, diff, fixture['revision'], now, now))
            self.event(db, run_id, 'received', {'mode': 'manual_candidate'})
            return run_id, True

    @staticmethod
    def row(db, run_id):
        row = db.execute('SELECT * FROM runs WHERE id=?', (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return row

    def get(self, run_id):
        with self.transaction() as db:
            result = dict(self.row(db, run_id))
            for key in ('idempotency_key', 'request_hash'):
                result.pop(key)
            result['verdict'] = json.loads(result['verdict']) if result['verdict'] else None
            result['events'] = [{**dict(row), 'data': json.loads(row['data'])} for row in db.execute(
                'SELECT id, phase, data, created_at FROM events WHERE run_id=? ORDER BY id', (run_id,))]
            return result

    def start(self, run_id):
        with self.transaction() as db:
            if self.row(db, run_id)['state'] != 'received':
                raise Conflict('Run has already started')
            self.set_state(db, run_id, 'verification')

    def record(self, run_id, check):
        with self.transaction() as db:
            self.event(db, run_id, check.phase, check.to_dict())

    def finish(self, run_id, verdict):
        with self.transaction() as db:
            db.execute('UPDATE runs SET verdict=? WHERE id=?', (json.dumps(verdict.to_dict()), run_id))
            self.set_state(db, run_id, verdict.state, verdict.reason)

    def check_digest(self, row, reviewed_digest):
        result = json.loads(row['verdict'])
        fixture = load_fixture(row['fixture_id'])
        if (fixture['revision'] != row['revision'] or result['fingerprint'] != fixture_fingerprint(fixture)
                or result['image'] != DockerRunner(fixture).image):
            raise Conflict('The fixture or environment changed; verification must be repeated')
        checks = [Check(**{k: v for k, v in check.items() if k != 'passed'}) for check in result['checks']]
        expected = approval_digest(fixture, result['image'], row['candidate_diff'], checks)
        if not hmac.compare_digest(reviewed_digest, expected) or not hmac.compare_digest(result['digest'], expected):
            raise Conflict('Reviewed digest does not match the verified artifact')

    def approve(self, run_id, reviewed_digest):
        with self.transaction() as db:
            row = self.row(db, run_id)
            if row['state'] not in ('awaiting_approval', 'approved', 'exported'):
                raise Conflict('Run is not eligible for approval')
            self.check_digest(row, reviewed_digest)
            if row['state'] == 'awaiting_approval':
                self.set_state(db, run_id, 'approved')

    def export(self, run_id):
        with self.transaction() as db:
            row = self.row(db, run_id)
            if row['state'] not in ('approved', 'exported'):
                raise Conflict('Patch requires verified human approval before export')
            self.check_digest(row, json.loads(row['verdict'])['digest'])
            if row['state'] == 'approved':
                self.set_state(db, run_id, 'exported')
            return row['candidate_diff']
