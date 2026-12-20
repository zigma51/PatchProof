"""Score recorded hypotheses against their cited excerpts using Future AGI's local eval SDK."""

import argparse
import json
from pathlib import Path

from runner.fixture import LOCAL
from server.store import Store


def score(run: dict) -> dict:
    from fi.evals import evaluate

    readings = {event['data']['id']: event['data']['excerpt'] for event in run['events']
                if event['phase'] == 'retrieval' and 'id' in event['data']}
    hypotheses = []
    for event in run['events']:
        if event['phase'] != 'hypothesis':
            continue
        data = event['data']
        ids = [citation['id'] for citation in data['citations']]
        if not ids or any(item not in readings for item in ids):
            hypotheses.append({'attempt': data['attempt'], 'status': 'unverified_citations'})
            continue
        context = '\n\n'.join(readings[item] for item in ids)
        result = evaluate('faithfulness', output=data['summary'], context=context)
        hypotheses.append({'attempt': data['attempt'], 'citation_ids': ids, 'score': result.score,
                           'passed': result.passed, 'reason': result.reason})
    checks = run['verdict']['checks'] if run['verdict'] else []
    return {'run_id': run['id'], 'model': run['model'], 'prompt_version': run['prompt_version'],
            'trace_id': (run['trace'] or {}).get('trace_id'), 'state': run['state'],
            'metric': 'Future AGI ai-evaluation faithfulness (local; approximate without NLI)',
            'hypotheses': hypotheses, 'deterministic_checks': [
                {'phase': check['phase'], 'passed': check['passed'], 'collected': len(check['tests']),
                 'failures': len(check['failures'])} for check in checks]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id')
    parser.add_argument('--database', type=Path, default=LOCAL / 'runs.sqlite3')
    args = parser.parse_args()
    run = Store(args.database, recover=False).get(args.run_id)
    if not run['verdict']:
        parser.error('Wait for the run to finish')
    result = score(run)
    target = LOCAL / 'evaluation' / f'{run["id"]}.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    print(f'Saved {target}')


if __name__ == '__main__':
    main()
