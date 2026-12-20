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
    def __init__(self, path: Path, *, recover=True):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL,
                    request_hash TEXT NOT NULL, fixture_id TEXT NOT NULL,
                    report TEXT NOT NULL, candidate_diff TEXT NOT NULL, revision TEXT NOT NULL,
                    state TEXT NOT NULL, reason TEXT, verdict TEXT,
                    mode TEXT NOT NULL DEFAULT 'manual_candidate', model TEXT, prompt_version TEXT,
                    trace TEXT, trace_journal TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                    phase TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id)
                );
            ''')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(runs)')}
            for column, definition in {'mode': "TEXT NOT NULL DEFAULT 'manual_candidate'", 'model': 'TEXT',
                                       'prompt_version': 'TEXT', 'trace': 'TEXT', 'trace_journal': 'TEXT'}.items():
                if column not in columns:
                    db.execute(f'ALTER TABLE runs ADD COLUMN {column} {definition}')
            if recover:
                for row in db.execute("SELECT id FROM runs WHERE state IN ('received', 'verification', 'baseline', 'investigation', 'candidate', 'reproduction')"):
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

    def create(self, key, fixture, report, diff, mode='manual_candidate'):
        payload = [fixture['id'], report, diff] if mode == 'manual_candidate' else [fixture['id'], report, diff, mode]
        request_hash = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
        with self.transaction() as db:
            row = db.execute('SELECT id, request_hash FROM runs WHERE idempotency_key=?', (key,)).fetchone()
            if row:
                if row['request_hash'] != request_hash:
                    raise Conflict('Idempotency key already used for a different request')
                return row['id'], False
            run_id = str(uuid.uuid4())
            now = timestamp()
            db.execute('''INSERT INTO runs (id, idempotency_key, request_hash, fixture_id, report,
                          candidate_diff, revision, mode, state, created_at, updated_at)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'received', ?, ?)''',
                       (run_id, key, request_hash, fixture['id'], report, diff or '', fixture['revision'], mode, now, now))
            self.event(db, run_id, 'received', {'mode': mode})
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
            for key in ('idempotency_key', 'request_hash', 'trace_journal'):
                result.pop(key)
            result['verdict'] = json.loads(result['verdict']) if result['verdict'] else None
            result['trace'] = json.loads(result['trace']) if result['trace'] else None
            result['events'] = [{**dict(row), 'data': json.loads(row['data'])} for row in db.execute(
                'SELECT id, phase, data, created_at FROM events WHERE run_id=? ORDER BY id', (run_id,))]
            return result

    def start(self, run_id, *, autonomous=False):
        with self.transaction() as db:
            if self.row(db, run_id)['state'] != 'received':
                raise Conflict('Run has already started')
            self.set_state(db, run_id, 'baseline' if autonomous else 'verification')

    def record(self, run_id, check):
        with self.transaction() as db:
            self.event(db, run_id, check.phase, check.to_dict())

    def record_agent_event(self, run_id, phase, data):
        transitions = {'baseline': 'investigation', 'hypothesis': 'investigation', 'reproduction': 'reproduction',
                       'test_frozen': 'investigation', 'candidate': 'candidate', 'regression': 'verification',
                       'candidate_rejected': 'investigation'}
        with self.transaction() as db:
            if phase in transitions:
                db.execute('UPDATE runs SET state=?, updated_at=? WHERE id=?', (transitions[phase], timestamp(), run_id))
            if phase == 'candidate':
                db.execute('UPDATE runs SET candidate_diff=? WHERE id=?', (data['diff'], run_id))
            if phase == 'agent_started':
                db.execute('UPDATE runs SET model=?, prompt_version=? WHERE id=?',
                           (data['model'], data['prompt_version'], run_id))
            self.event(db, run_id, phase, data)

    def finish(self, run_id, verdict, repair=None):
        with self.transaction() as db:
            db.execute('UPDATE runs SET verdict=? WHERE id=?', (json.dumps(verdict.to_dict()), run_id))
            if repair is not None:
                db.execute('''UPDATE runs SET candidate_diff=?, model=?, prompt_version=?, trace=?, trace_journal=?
                              WHERE id=?''', (repair.diff, repair.model, repair.prompt_version,
                                              json.dumps(repair.trace), json.dumps(repair.journal), run_id))
            self.set_state(db, run_id, verdict.state, verdict.reason)

    def trace_journal(self, run_id):
        with self.transaction() as db:
            row = self.row(db, run_id)
            if not row['trace_journal'] or not row['trace']:
                raise Conflict('No completed agent trace to retry')
            if not json.loads(row['trace'])['retryable']:
                raise Conflict('Trace was already sent')
            return json.loads(row['trace_journal'])

    def update_trace(self, run_id, status):
        with self.transaction() as db:
            db.execute('UPDATE runs SET trace=?, updated_at=? WHERE id=?', (json.dumps(status), timestamp(), run_id))
            self.event(db, run_id, 'trace_retry', status)

    def check_digest(self, row, reviewed_digest):
        result = json.loads(row['verdict'])
        fixture = load_fixture(row['fixture_id'])
        if (fixture['revision'] != row['revision'] or result['fingerprint'] != fixture_fingerprint(fixture)
                or result['image'] != DockerRunner(fixture).image):
            raise Conflict('The fixture or environment changed; verification must be repeated')
        checks = [Check(**{k: v for k, v in check.items() if k != 'passed'}) for check in result['checks']]
        expected = approval_digest(fixture, result['image'], row['candidate_diff'], checks, result.get('regression_source'))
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
