"""Run the prepared historical candidate and a deliberately narrow challenge."""

import difflib
import json
import subprocess
from pathlib import Path

from runner.fixture import LOCAL, load_fixture
from runner.verdict import verify


def candidates(fixture: dict) -> dict[str, str]:
    checkout = LOCAL / 'checkouts' / 'python-slugify'
    path = fixture['production_paths'][0]
    base = fixture['revision']
    fix = fixture['reference_revision']
    reference = subprocess.check_output(['git', '-C', str(checkout), 'diff', base, fix, '--', path], text=True)
    source = subprocess.check_output(['git', '-C', str(checkout), 'show', f'{base}:{path}'], text=True)
    narrow = source.replace("if algorithm == 'modern':\n            text = HEX_PATTERN.sub",
                            "if algorithm == 'modern':\n            text = text.replace('&#X41;', '&#x41;')\n            text = HEX_PATTERN.sub", 1)
    if narrow == source:
        raise RuntimeError('Challenge target did not match pinned source')
    challenge = f'diff --git a/{path} b/{path}\n' + ''.join(difflib.unified_diff(
        source.splitlines(keepends=True), narrow.splitlines(keepends=True), f'a/{path}', f'b/{path}'))
    return {'reference': reference, 'narrow_challenge': challenge}


def main() -> None:
    fixture = load_fixture()
    destination = LOCAL / 'evidence' / fixture['id']
    destination.mkdir(parents=True, exist_ok=True)
    expected = {'reference': 'awaiting_approval', 'narrow_challenge': 'blocked'}
    for name, diff in candidates(fixture).items():
        verdict = verify(fixture, diff)
        (destination / f'{name}.json').write_text(json.dumps(verdict.to_dict(), indent=2))
        (destination / f'{name}.patch').write_text(diff)
        print(f'{name}: {verdict.state} ({verdict.reason})', flush=True)
        for check in verdict.checks:
            print(f'  {check.phase}: {len(check.tests)} tests, exit={check.exit_code}, '
                  f'{check.duration}s, {check.incomplete or "complete"}', flush=True)
        if verdict.state != expected[name]:
            raise SystemExit(f'Unexpected verdict; see {destination / (name + ".json")}')


if __name__ == '__main__':
    main()
