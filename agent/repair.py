"""Autonomous repair state machine; only the verifier can make a patch eligible."""

import json
import os
import time
from dataclasses import dataclass

from agent.model import ModelUnavailable, OpenAIModel, configured_model
from agent.prompt import PROMPT_VERSION, SYSTEM, TOOLS
from agent.tools import SourceTools, ToolError
from agent.tracing import TraceJournal, export_trace
from runner.docker_runner import DockerRunner
from runner.verdict import Verdict, reproduced, verify_candidate


@dataclass
class RepairResult:
    verdict: Verdict
    diff: str
    trace: dict
    journal: dict
    model: str
    prompt_version: str = PROMPT_VERSION


def generate_test(fixture, text, options, expected):
    # The fixture's reported example is a host-owned contract. Generate Python from literal values.
    example = fixture['reproduction_example']
    defaults = {'algorithm': 'legacy', 'allow_unicode': False, 'hexadecimal': True, 'lowercase': True}
    expected_value = fixture['reproduction_failure']['expected']
    if (text != example['text'] or not isinstance(options, dict) or not options.keys() <= defaults.keys()
            or {**defaults, **options} != {**defaults, **example['options']} or expected != expected_value):
        raise ToolError('Use the reported assertion exactly: ' + json.dumps({**example, 'expected': expected_value}))
    options = example['options']
    return ('from slugify import slugify\n\n\n'
            'def test_uppercase_hex_reference():\n'
            f'    actual = slugify({text!r}, **{options!r})\n'
            f'    expected = {expected!r}\n'
            '    assert actual == expected, f"PATCHPROOF: expected={expected!r} actual={actual!r}"\n')


class Repair:
    def __init__(self, fixture, report, run_id, emit, model=None, runner=None):
        self.fixture, self.report, self.run_id = fixture, report, run_id
        self.emit = emit
        self.model = model
        self.runner = runner
        self.model_name = model.name if model is not None else configured_model()
        self.trace = TraceJournal(run_id, self.model_name, PROMPT_VERSION)
        self.deadline = time.monotonic() + min(600, max(5, float(os.getenv('PATCHPROOF_TIME_BUDGET', '150'))))
        self.token_budget = min(500000, max(1000, int(os.getenv('PATCHPROOF_TOKEN_BUDGET', '70000'))))
        self.tokens = 0
        self.baseline = self.reproduction = None
        self.regression = None
        self.source = None
        self.hypothesis = None
        self.diff = ''
        self.attempts = 0
        self.verified_attempts = 0
        self.verdict = None

    def remaining(self):
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise ModelUnavailable('Repair time budget exhausted')
        return seconds

    def check(self, phase, regression=None):
        remaining = self.remaining()
        self.runner.timeout = min(30, remaining)
        with self.trace.step(f'verification.{phase}', 'tool', phase=phase) as attributes:
            check = self.runner.check(phase, regression_source=regression)
            attributes.update(passed=check.passed, tests=len(check.tests), failures=len(check.failures),
                              exit_code=check.exit_code if check.exit_code is not None else -1)
        self.emit(phase, {**check.to_dict(), 'attempt': self.attempts})
        return check

    def record_candidate_check(self, check):
        ended = time.time_ns()
        self.trace.steps.append({'name': f'verification.{check.phase}', 'kind': 'tool', 'started': ended - int(check.duration * 1e9),
                                 'ended': ended, 'attributes': {'attempt': self.attempts, 'passed': check.passed,
                                                               'tests': len(check.tests), 'failures': len(check.failures)}})
        self.emit(check.phase, {**check.to_dict(), 'attempt': self.attempts})

    def dispatch(self, name, args):
        if not isinstance(args, dict):
            raise ToolError('Tool arguments must be an object')
        if name in ('list_files', 'read_file', 'search'):
            result = getattr(self.source, name)(**args)
            if name == 'read_file':
                self.emit('retrieval', result)
            else:
                self.emit('retrieval', {'tool': name, 'count': len(next(iter(result.values())))})
            return result
        if name == 'record_hypothesis':
            summary = args['summary']
            if not isinstance(summary, str) or not summary.strip() or len(summary) > 2000:
                raise ToolError('Write a bounded, nonempty hypothesis')
            citations = self.source.citations(args['evidence_ids'])
            self.hypothesis = summary
            self.emit('hypothesis', {'summary': summary, 'citations': citations, 'attempt': self.attempts + 1})
            return {'recorded': True, 'citations': citations}
        if name == 'propose_test':
            if not self.hypothesis:
                raise ToolError('Record a source-backed hypothesis first')
            if self.regression is not None:
                raise ToolError('Regression test is already frozen')
            regression = generate_test(self.fixture, **args)
            check = self.check('reproduction', regression)
            if not reproduced(check, self.fixture):
                raise ToolError('Assertion did not reproduce the reported failure')
            self.regression, self.reproduction = regression, check
            self.emit('test_frozen', {'source': regression, 'expected': args['expected'],
                                     'actual': self.fixture['reproduction_failure']['actual']})
            return {'frozen': True, 'expected': args['expected'], 'actual': self.fixture['reproduction_failure']['actual']}
        if name == 'propose_patch':
            if not self.regression or not self.hypothesis:
                raise ToolError('Freeze the regression and record the current hypothesis first')
            if self.attempts >= 2 or self.attempts != self.verified_attempts:
                raise ToolError('Verify the current candidate first; maximum two candidates')
            diff = self.source.build_diff(args['edits'])
            self.attempts += 1
            self.diff = diff
            self.emit('candidate', {'diff': diff, 'attempt': self.attempts})
            return {'attempt': self.attempts, 'diff': diff}
        if name == 'request_checks':
            if not self.diff or self.attempts == self.verified_attempts:
                raise ToolError('Propose a fresh candidate first')
            self.runner.timeout = min(30, self.remaining() / 3)
            self.verified_attempts = self.attempts
            with self.trace.step('verification.candidate', 'tool', attempt=self.attempts) as attributes:
                verdict = verify_candidate(self.fixture, self.diff, self.runner, self.baseline, self.reproduction,
                                           self.record_candidate_check, self.regression)
                attributes.update(state=verdict.state, checks=len(verdict.checks))
            self.verdict = verdict
            if verdict.state == 'awaiting_approval':
                if time.monotonic() >= self.deadline:
                    self.verdict = Verdict('incomplete', 'Repair time budget exhausted', verdict.checks)
                    raise ModelUnavailable('Repair time budget exhausted')
                return {'verified': True}
            self.emit('candidate_rejected', {'attempt': self.attempts, 'reason': verdict.reason})
            self.hypothesis = None
            # Independent check inputs and logs are withheld from the model. The reviewer sees the full evidence.
            return {'verified': False, 'reason': verdict.reason, 'checks': [
                {'phase': check.phase, 'passed': check.passed, 'collected': len(check.tests),
                 'failures': len(check.failures), 'errors': len(check.errors),
                 **({'failure_excerpts': [failure[:700] for failure in (check.failures + check.errors)[:2]]}
                    if check.phase != 'independent' else {})} for check in verdict.checks[2:]]}
        if name == 'needs_clarification':
            self.verdict = Verdict('needs_clarification', str(args['reason'])[:1000], self.public_checks())
            return {'stopped': True}
        raise ToolError('Unknown tool')

    def public_checks(self):
        return [check for check in (self.baseline, self.reproduction) if check is not None]

    def execute(self):
        self.emit('agent_started', {'model': self.model_name, 'prompt_version': PROMPT_VERSION})
        if self.report.strip() != self.fixture['report']:
            return Verdict('needs_clarification', 'This fixture supports its pinned historical report. Select that report to continue.', [])
        self.model = self.model or OpenAIModel()
        self.runner = self.runner or DockerRunner(self.fixture)
        self.baseline = self.check('baseline')
        if not self.baseline.passed:
            return Verdict('blocked', 'Baseline failed or was incomplete', [self.baseline])
        self.source = SourceTools(self.fixture)
        messages = [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': json.dumps({
            'report': self.report, 'revision': self.fixture['revision'], 'production_paths': self.fixture['production_paths']})}]
        for turn in range(16):
            remaining = self.remaining()
            # UTF-8 bytes give a conservative upper bound for the serialized context tokens.
            estimate = len(json.dumps([messages, TOOLS], ensure_ascii=False).encode())
            budget = self.token_budget - self.tokens - estimate - 256
            if budget < 128:
                if self.diff and self.attempts > self.verified_attempts:
                    self.dispatch('request_checks', {})
                    return self.verdict
                raise ModelUnavailable('Repair token budget exhausted')
            with self.trace.step('model.call', 'llm', turn=turn + 1, model=self.model_name) as attributes:
                reply = self.model.complete(messages, TOOLS, max_tokens=budget, timeout=min(remaining, 45))
                self.tokens += reply.tokens
                attributes.update(input_tokens=reply.input_tokens, output_tokens=reply.output_tokens,
                                  total_tokens=reply.tokens, tool_calls=len(reply.calls))
            self.emit('model_call', {'turn': turn + 1, 'tokens': reply.tokens, 'total_tokens': self.tokens,
                                     'model': self.model_name})
            if self.tokens > self.token_budget:
                raise ModelUnavailable('Repair token budget exhausted')
            if not reply.calls:
                raise ModelUnavailable('Model did not return a tool call')
            messages.append(reply.message)
            for call in reply.calls[:8]:
                self.remaining()
                kind = 'retriever' if call.name in ('list_files', 'read_file', 'search') else 'tool'
                with self.trace.step(f'tool.{call.name if call.name in {t["function"]["name"] for t in TOOLS} else "unknown"}', kind) as attributes:
                    try:
                        result = self.dispatch(call.name, call.arguments)
                        attributes['outcome'] = 'ok'
                    except (ToolError, KeyError, TypeError, ValueError) as error:
                        result = {'error': str(error)[:500]}
                        attributes['outcome'] = 'rejected'
                        self.emit('tool_rejected', {'tool': call.name, 'reason': result['error']})
                messages.append({'role': 'tool', 'tool_call_id': call.id, 'content': json.dumps(result)})
                if self.verdict and (self.verdict.state in ('awaiting_approval', 'needs_clarification') or self.verified_attempts == 2):
                    return self.verdict
            if len(reply.calls) > 8:
                raise ModelUnavailable('Model exceeded the per-turn tool-call limit')
        if self.diff and self.attempts > self.verified_attempts:
            self.dispatch('request_checks', {})
            return self.verdict
        return Verdict('blocked', 'Repair tool-call budget exhausted',
                       self.verdict.checks if self.verdict else self.public_checks(), regression_source=self.regression)

    def run(self):
        try:
            verdict = self.execute()
        except (ModelUnavailable, RuntimeError, OSError) as error:
            verdict = Verdict('incomplete', str(error), self.verdict.checks if self.verdict else self.public_checks())
        journal = self.trace.finish(verdict.state)
        status = export_trace(journal)
        self.emit('trace', status)
        return RepairResult(verdict, self.diff, status, journal, self.model_name)
