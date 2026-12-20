"""Read-only access to pinned production and test files, plus validated edits."""

import difflib
import hashlib
import subprocess

from runner.fixture import LOCAL


class ToolError(ValueError):
    pass


class SourceTools:
    def __init__(self, fixture):
        self.checkout = LOCAL / 'checkouts' / 'python-slugify'
        self.revision = fixture['revision']
        self.production = set(fixture['production_paths'])
        paths = subprocess.check_output(['git', '-C', str(self.checkout), 'ls-tree', '-r', '--name-only',
                                         self.revision], text=True).splitlines()
        self.paths = sorted(path for path in paths if path in fixture['suite'] or path.startswith('slugify/')
                            and path.endswith('.py'))
        self.evidence = {}

    def source(self, path):
        if path not in self.paths:
            raise ToolError('Path is outside the pinned source allowlist')
        return subprocess.check_output(['git', '-C', str(self.checkout), 'show', f'{self.revision}:{path}'], text=True)

    def list_files(self, prefix=''):
        return {'files': [path for path in self.paths if path.startswith(prefix)][:100]}

    def read_file(self, path, start, end):
        lines = self.source(path).splitlines()
        if not isinstance(start, int) or not isinstance(end, int) or start < 1 or end < start or end - start >= 100:
            raise ToolError('Read a valid range of at most 100 lines')
        if end > len(lines):
            raise ToolError(f'File contains {len(lines)} lines')
        excerpt = '\n'.join(f'{index}: {lines[index - 1]}' for index in range(start, end + 1))
        evidence_id = hashlib.sha256(f'{self.revision}:{path}:{start}:{end}'.encode()).hexdigest()[:16]
        result = {'id': evidence_id, 'path': path, 'start': start, 'end': end, 'excerpt': excerpt}
        self.evidence[evidence_id] = result
        return result

    def search(self, query):
        if not query or len(query) > 200:
            raise ToolError('Search requires a short literal string')
        matches = []
        for path in self.paths:
            for number, line in enumerate(self.source(path).splitlines(), 1):
                if query.lower() in line.lower():
                    matches.append({'path': path, 'line': number, 'excerpt': line[:240]})
                    if len(matches) == 25:
                        return {'matches': matches, 'truncated': True}
        return {'matches': matches, 'truncated': False}

    def citations(self, ids):
        if not ids or len(ids) > 6 or not all(item in self.evidence for item in ids):
            raise ToolError('Read relevant source ranges and cite their returned evidence IDs')
        return [{key: self.evidence[item][key] for key in ('id', 'path', 'start', 'end')} for item in ids]

    def build_diff(self, edits):
        if not edits or len(edits) > 8:
            raise ToolError('Provide between one and eight exact text replacements')
        original, modified = {}, {}
        for edit in edits:
            path, old, new = edit['path'], edit['old'], edit['new']
            if path not in self.production:
                raise ToolError('Only designated production paths are editable')
            if not old or old == new or len(old) + len(new) > 20000:
                raise ToolError('Replacement must be nonempty, changed, and bounded')
            if path not in original:
                original[path] = modified[path] = self.source(path)
            if modified[path].count(old) != 1:
                raise ToolError('Old text must match exactly once on the current candidate')
            modified[path] = modified[path].replace(old, new, 1)
        parts = []
        for path, source in original.items():
            if source == modified[path]:
                continue
            parts.append(f'diff --git a/{path} b/{path}\n' + ''.join(difflib.unified_diff(
                source.splitlines(keepends=True), modified[path].splitlines(keepends=True), f'a/{path}', f'b/{path}')))
        if not parts:
            raise ToolError('Candidate has no changes')
        return ''.join(parts)
