"""Run host-selected pytest checks in bounded, disposable containers."""

import hashlib
import os
import selectors
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path

from runner.fixture import fixture_fingerprint, image_tag

MAX_OUTPUT = 512_000
MAX_REPORT = 2_000_000


@dataclass
class Check:
    phase: str
    command: list[str]
    exit_code: int | None
    duration: float
    output: str
    tests: list[str]
    failures: list[str]
    skipped: list[str]
    errors: list[str]
    incomplete: str | None = None
    report_digest: str | None = None

    @property
    def passed(self) -> bool:
        return (self.exit_code == 0 and bool(self.tests) and not self.incomplete
                and not self.failures and not self.errors and not self.skipped)

    def to_dict(self) -> dict:
        return {**asdict(self), 'passed': self.passed}


def docker(*arguments: str, timeout: int = 20) -> str:
    result = subprocess.run(['docker', *arguments], text=True, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or 'Docker command failed')
    return result.stdout.strip()


def capture(container: str, limit: float) -> tuple[int | None, str, str | None]:
    output = bytearray()
    process = subprocess.Popen(['docker', 'start', '-a', container], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
    deadline = time.monotonic() + limit
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, output.decode(errors='replace'), 'Wall-clock timeout'
            if not selector.select(remaining):
                continue
            block = os.read(process.stdout.fileno(), 65536)
            if not block:
                return process.wait(timeout=max(0.1, remaining)), output.decode(errors='replace'), None
            output.extend(block[:MAX_OUTPUT - len(output)])
            if len(output) >= MAX_OUTPUT:
                return None, output.decode(errors='replace'), 'Output limit exceeded'
    finally:
        selector.close()
        if process.poll() is None:
            process.kill()
        process.wait()
        process.stdout.close()


def read_report(report: Path, check: Check) -> None:
    if not report.is_file() or report.is_symlink() or report.stat().st_size > MAX_REPORT:
        raise ValueError('Missing or oversized test report')
    raw = report.read_bytes()
    check.report_digest = hashlib.sha256(raw).hexdigest()
    root = ET.fromstring(raw)
    suites = [root] if root.tag == 'testsuite' else root.findall('testsuite')
    if not suites:
        raise ValueError('Missing test suite summary')
    cases = root.findall('.//testcase')
    for case in cases:
        identity = f"{case.attrib['classname']}::{case.attrib['name']}"
        check.tests.append(identity)
        for tag, destination in [('failure', check.failures), ('error', check.errors), ('skipped', check.skipped)]:
            for item in case.findall(tag):
                destination.append(f'{identity}: {item.attrib.get("message", "")}\n{item.text or ""}')
    if len(set(check.tests)) != len(check.tests):
        raise ValueError('Duplicate test identities in report')
    for attribute, actual in [('tests', len(check.tests)), ('failures', len(check.failures)),
                              ('errors', len(check.errors)), ('skipped', len(check.skipped))]:
        if sum(int(suite.attrib[attribute]) for suite in suites) != actual:
            raise ValueError(f'Inconsistent test report {attribute} count')
    if not check.tests:
        raise ValueError('No tests collected')


class DockerRunner:
    def __init__(self, fixture: dict, timeout: float = 30):
        self.fixture = fixture
        self.timeout = timeout
        self.image = docker('image', 'inspect', '--format', '{{.Id}}', image_tag(fixture))
        fingerprint = docker('image', 'inspect', '--format', '{{index .Config.Labels "org.patchproof.fixture"}}', self.image)
        if fingerprint != fixture_fingerprint(fixture):
            raise RuntimeError('Fixture image does not match the current pinned checks; rebuild it')

    def check(self, phase: str, files: dict[str, bytes] | None = None,
              regression_source: str | None = None) -> Check:
        targets = {'baseline': self.fixture['suite'], 'reproduction': ['/checks/regression.py'],
                   'regression': ['/checks/regression.py'], 'suite': self.fixture['suite'],
                   'independent': ['/checks/independent.py']}[phase]
        command = ['python', '-m', 'pytest', '-p', 'no:cacheprovider', '--junitxml=/results/junit.xml',
                   '--color=no', '-q', *targets]
        start = time.monotonic()
        check = Check(phase, command, None, 0, '', [], [], [], [])
        container = None
        try:
            container = docker('create', '--network', 'none', '--cap-drop', 'ALL', '--security-opt',
                               'no-new-privileges', '--memory', '384m', '--memory-swap', '384m', '--cpus', '1',
                               '--pids-limit', '64', '--ulimit', 'fsize=2097152:2097152',
                               '--tmpfs', '/tmp:rw,nosuid,nodev,size=16m',
                               '--user', '10001:10001', '--log-driver', 'none', self.image, *targets)
            with tempfile.TemporaryDirectory(prefix='patchproof-check-') as directory:
                scratch = Path(directory)
                if regression_source is not None and phase in ('regression', 'reproduction'):
                    test_file = scratch / 'regression.py'
                    test_file.write_text(regression_source)
                    test_file.chmod(0o444)
                    docker('cp', str(test_file), f'{container}:/checks/regression.py')
                for path, content in (files or {}).items():
                    if path not in self.fixture['production_paths']:
                        raise ValueError('Disallowed production path')
                    local = scratch / 'source'
                    local.write_bytes(content)
                    local.chmod(0o444)
                    docker('cp', str(local), f'{container}:/repo/{path}')
                check.exit_code, check.output, check.incomplete = capture(container, self.timeout)
                if check.incomplete is None:
                    report = scratch / 'junit.xml'
                    docker('cp', f'{container}:/results/junit.xml', str(report))
                    read_report(report, check)
        except (RuntimeError, ValueError, KeyError, ET.ParseError, OSError, subprocess.TimeoutExpired) as error:
            check.incomplete = str(error)
        finally:
            if container:
                try:
                    docker('rm', '-f', container)
                except (RuntimeError, subprocess.TimeoutExpired) as error:
                    check.incomplete = f'Container cleanup failed: {error}'
            check.duration = round(time.monotonic() - start, 3)
        return check
