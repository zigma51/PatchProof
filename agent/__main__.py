"""Submit an autonomous repair through the running local API from the terminal."""

import argparse
import json
import time
import urllib.request
import uuid

from runner.fixture import load_fixture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', help='Override the pinned historical report')
    parser.add_argument('--api', default='http://127.0.0.1:8000', help='Running PatchProof API')
    args = parser.parse_args()
    fixture = load_fixture()
    body = json.dumps({'fixture_id': fixture['id'], 'report': args.report or fixture['report'],
                       'mode': 'autonomous'}).encode()
    request = urllib.request.Request(args.api + '/runs', data=body, headers={
        'Content-Type': 'application/json', 'Idempotency-Key': str(uuid.uuid4())})
    with urllib.request.urlopen(request, timeout=10) as response:
        run_id = json.load(response)['id']
    print(f'Run {run_id}', flush=True)
    seen = set()
    while True:
        with urllib.request.urlopen(args.api + f'/runs/{run_id}', timeout=10) as response:
            run = json.load(response)
        for event in run['events']:
            if event['id'] in seen:
                continue
            seen.add(event['id'])
            data = event['data']
            detail = data.get('summary') or data.get('reason') or data.get('status') or ''
            if 'tests' in data:
                detail = f"{len(data['tests'])} tests, exit={data['exit_code']}, {data['duration']}s"
            print(f'{event["phase"]}: {detail}', flush=True)
        if run['state'] in ('awaiting_approval', 'blocked', 'incomplete', 'needs_clarification', 'approved', 'exported'):
            print(f'{run["state"]}: {run["reason"]}', flush=True)
            print(f'Review at http://127.0.0.1:5173/?run={run_id}', flush=True)
            return
        time.sleep(0.75)


if __name__ == '__main__':
    main()
