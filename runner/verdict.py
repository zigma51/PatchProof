"""Host-owned decision and digest for a verified patch."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from runner.docker_runner import Check, DockerRunner
from runner.fixture import FIXTURES, LOCAL, fixture_fingerprint
from runner.patches import PatchRejected, patched_files


@dataclass
class Verdict:
    state: str
    reason: str
    checks: list[Check]
    digest: str | None = None
    image: str | None = None
    fingerprint: str | None = None
    regression_source: str | None = None

    def to_dict(self):
        return {'state': self.state, 'reason': self.reason, 'digest': self.digest,
                'image': self.image, 'fingerprint': self.fingerprint,
                'regression_source': self.regression_source,
                'checks': [check.to_dict() for check in self.checks]}


def reproduced(check: Check, fixture: dict) -> bool:
    failure = fixture['reproduction_failure']
    expected = f"PATCHPROOF: expected={failure['expected']!r} actual={failure['actual']!r}"
    return (check.exit_code == 1 and not check.incomplete and not check.errors and not check.skipped
            and len(check.tests) == len(check.failures) == 1
            and check.tests[0].endswith(f"::{failure['test']}")
            and expected in check.failures[0])


def approval_digest(fixture: dict, image: str, diff: str, checks: list[Check],
                    regression_source: str | None = None) -> str:
    regression = FIXTURES / fixture['id'] / 'regression.py'
    independent = FIXTURES / fixture['id'] / 'independent.py'
    payload = {'revision': fixture['revision'], 'image': image, 'patch': diff,
               'regression': hashlib.sha256(regression.read_bytes()).hexdigest(),
               'independent': hashlib.sha256(independent.read_bytes()).hexdigest(),
               'fixture': fixture_fingerprint(fixture), 'reports': [check.report_digest for check in checks]}
    if regression_source is not None:
        payload['generated_regression'] = hashlib.sha256(regression_source.encode()).hexdigest()
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def verify_candidate(fixture: dict, diff: str, runner: DockerRunner, baseline: Check,
                     reproduction: Check, on_check=None, regression_source: str | None = None) -> Verdict:
    checks = [baseline, reproduction]

    def run_check(phase, files=None):
        check = runner.check(phase, files, regression_source=regression_source)
        checks.append(check)
        if on_check:
            on_check(check)
        return check

    try:
        if not baseline.passed:
            return Verdict('blocked', 'Baseline did not pass with a nonempty test suite', checks)
        if not reproduced(reproduction, fixture):
            return Verdict('blocked', 'Original revision did not reproduce the reported assertion', checks)
        files = patched_files(diff, fixture, LOCAL / 'checkouts' / 'python-slugify')
        for phase in ('regression', 'suite', 'independent'):
            run_check(phase, files)
        for check in checks[2:]:
            if not check.passed:
                return Verdict('blocked', f'{check.phase} check failed or was incomplete', checks)
        if set(checks[3].tests) != set(baseline.tests):
            return Verdict('blocked', 'Original suite test identities changed', checks)
        if checks[2].tests != reproduction.tests:
            return Verdict('blocked', 'Regression test identity changed', checks)
        if len(checks[4].tests) != fixture['independent_count']:
            return Verdict('blocked', 'Independent test count changed', checks)
        return Verdict('awaiting_approval', 'All required checks passed', checks,
                       approval_digest(fixture, runner.image, diff, checks, regression_source), runner.image,
                       fixture_fingerprint(fixture), regression_source)
    except (PatchRejected, RuntimeError, OSError) as error:
        return Verdict('blocked', str(error), checks)


def verify(fixture: dict, diff: str, runner: DockerRunner | None = None, on_check=None) -> Verdict:
    checks = []
    try:
        runner = runner or DockerRunner(fixture)
        baseline = runner.check('baseline')
        checks.append(baseline)
        if on_check:
            on_check(baseline)
        if not baseline.passed:
            return Verdict('blocked', 'Baseline did not pass with a nonempty test suite', checks)
        reproduction = runner.check('reproduction')
        checks.append(reproduction)
        if on_check:
            on_check(reproduction)
        return verify_candidate(fixture, diff, runner, baseline, reproduction, on_check)
    except (RuntimeError, OSError) as error:
        return Verdict('blocked', str(error), checks)
