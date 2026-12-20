"""Validate and apply a production-only unified diff on a fresh snapshot."""

import re
import subprocess
import tempfile
from pathlib import Path

MAX_PATCH_BYTES = 100_000
HEADER = re.compile(r'^diff --git a/([a-zA-Z0-9_./-]+) b/([a-zA-Z0-9_./-]+)$', re.M)


class PatchRejected(ValueError):
    pass


def patched_files(diff: str, fixture: dict, checkout: Path) -> dict[str, bytes]:
    if not diff or len(diff.encode()) > MAX_PATCH_BYTES or '\x00' in diff:
        raise PatchRejected('Missing or oversized text patch')
    headers = HEADER.findall(diff)
    paths = {before for before, after in headers if before == after}
    allowed = set(fixture['production_paths'])
    if not headers or len(paths) != len(headers) or not paths <= allowed:
        raise PatchRejected('Patch modifies a path outside the production allowlist')
    if len(re.findall(r'^diff --git ', diff, re.M)) != len(headers):
        raise PatchRejected('Malformed patch header')
    if re.search(r'^(?:new file mode|deleted file mode|old mode|new mode|rename |copy |GIT binary patch|Binary files)', diff, re.M):
        raise PatchRejected('Only in-place text edits are permitted')
    with tempfile.TemporaryDirectory(prefix='patchproof-') as directory:
        root = Path(directory)
        originals = {}
        for path in paths:
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            original = subprocess.check_output(['git', '-C', str(checkout), 'show', f"{fixture['revision']}:{path}"])
            target.write_bytes(original)
            originals[path] = original
        result = subprocess.run(['git', 'apply', '--whitespace=nowarn', '-'], cwd=root,
                                input=diff, text=True, capture_output=True)
        if result.returncode:
            raise PatchRejected(result.stderr.strip() or 'Patch could not be applied')
        files = {str(path.relative_to(root)) for path in root.rglob('*') if path.is_file() or path.is_symlink()}
        if files != paths or any((root / path).is_symlink() for path in paths):
            raise PatchRejected('Patch changed the snapshot structure')
        changed = {path: (root / path).read_bytes() for path in paths}
        if all(changed[path] == originals[path] for path in paths):
            raise PatchRejected('Patch makes no changes')
        return changed
