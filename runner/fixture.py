"""Prepare the allowlisted historical fixture without its Git history."""

import io
import hashlib
import json
import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'evals' / 'fixtures'
LOCAL = ROOT / '.local'
FIXTURE_ID = 'slugify-uppercase-hex'


def load_fixture(fixture_id: str = FIXTURE_ID) -> dict:
    if fixture_id != FIXTURE_ID:
        raise ValueError('Unknown fixture')
    return json.loads((FIXTURES / fixture_id / 'manifest.json').read_text())


def prepare(fixture_id: str = FIXTURE_ID) -> Path:
    fixture = load_fixture(fixture_id)
    checkout = LOCAL / 'checkouts' / 'python-slugify'
    if not checkout.exists():
        checkout.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', 'clone', fixture['repository'], str(checkout)], check=True)
    archive = subprocess.check_output(['git', '-C', str(checkout), 'archive', fixture['revision']])
    context = LOCAL / 'images' / fixture_id
    source = context / 'checkout'
    if source.exists():
        shutil.rmtree(source)
    source.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(source, filter='data')
    checks = context / 'checks'
    checks.mkdir(exist_ok=True)
    for name in ('regression.py', 'independent.py'):
        shutil.copyfile(FIXTURES / fixture_id / name, checks / name)
    for name in ('Dockerfile', 'requirements.txt'):
        shutil.copyfile(ROOT / 'runner' / name, context / name)
    return context


def image_tag(fixture: dict) -> str:
    return f"patchproof/{fixture['id']}:{fixture['revision'][:12]}"


def fixture_fingerprint(fixture: dict) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps(fixture, sort_keys=True).encode())
    for path in (FIXTURES / fixture['id'] / 'regression.py',
                 FIXTURES / fixture['id'] / 'independent.py',
                 ROOT / 'runner' / 'Dockerfile', ROOT / 'runner' / 'requirements.txt'):
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


if __name__ == '__main__':
    fixture = load_fixture()
    context = prepare()
    subprocess.run(['docker', 'build', '--build-arg', f'FIXTURE_FINGERPRINT={fixture_fingerprint(fixture)}',
                    '-t', image_tag(fixture), str(context)], check=True)
