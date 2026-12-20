"""Regression checks for candidate integrity and the persisted approval flow."""

import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from evals.verify_demo import candidates
from runner.fixture import LOCAL, load_fixture
from runner.patches import PatchRejected, patched_files
from server.main import create_app


def test_rejects_test_edit():
    fixture = load_fixture()
    checkout = LOCAL / 'checkouts' / 'python-slugify'
    diff = subprocess.check_output(['git', '-C', str(checkout), 'diff', fixture['revision'],
                                   fixture['reference_revision'], '--', 'test_release.py'], text=True)
    with pytest.raises(PatchRejected, match='production allowlist'):
        patched_files(diff, fixture, checkout)


def wait_for_verdict(client, run_id):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        result = client.get(f'/runs/{run_id}').json()
        if result['verdict'] is not None:
            return result
        time.sleep(0.1)
    pytest.fail('Run did not complete')


def test_verified_export_and_blocked_challenge(tmp_path):
    fixture = load_fixture()
    patches = candidates(fixture)
    with TestClient(create_app(tmp_path / 'runs.sqlite3')) as client:
        body = {'fixture_id': fixture['id'], 'report': fixture['report'], 'candidate_diff': patches['reference']}
        headers = {'Idempotency-Key': 'good-candidate'}
        response = client.post('/runs', json=body, headers=headers)
        assert response.status_code == 202
        run_id = response.json()['id']
        assert client.post('/runs', json=body, headers=headers).json()['id'] == run_id
        assert client.get(f'/runs/{run_id}/patch').status_code == 409
        run = wait_for_verdict(client, run_id)
        assert run['state'] == 'awaiting_approval', run['verdict']
        assert [event['phase'] for event in run['events']] == [
            'received', 'verification', 'baseline', 'reproduction', 'regression', 'suite',
            'independent', 'awaiting_approval']
        assert client.post(f'/runs/{run_id}/approve', json={'digest': '0' * 64}).status_code == 409
        assert client.get(f'/runs/{run_id}/patch').status_code == 409
        digest = run['verdict']['digest']
        assert client.post(f'/runs/{run_id}/approve', json={'digest': digest}).json()['state'] == 'approved'
        assert client.get(f'/runs/{run_id}/patch').text == patches['reference']
        assert client.get(f'/runs/{run_id}').json()['state'] == 'exported'

        body['candidate_diff'] = patches['narrow_challenge']
        assert client.post('/runs', json=body, headers=headers).status_code == 409
        blocked = client.post('/runs', json=body, headers={'Idempotency-Key': 'bad-candidate'}).json()['id']
        result = wait_for_verdict(client, blocked)
        assert result['state'] == 'blocked'
        assert result['verdict']['checks'][-1]['phase'] == 'independent'
        assert client.post(f'/runs/{blocked}/approve', json={'digest': digest}).status_code == 409
        assert client.get(f'/runs/{blocked}/patch').status_code == 409
