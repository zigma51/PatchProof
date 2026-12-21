"""Exercise the autonomous control loop with a deterministic function-calling model double."""

import json

from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent.model import ModelReply, ToolCall
from agent.tracing import TraceJournal, export_trace
from runner.fixture import load_fixture
from server.main import create_app
from tests.test_verification import wait_for_verdict


def test_regression_accepts_explicit_default_options():
    from agent.repair import generate_test
    fixture = load_fixture()
    minimal = generate_test(fixture, '&#X41;', {'algorithm': 'modern'}, 'a')
    assert generate_test(fixture, '&#X41;', {'algorithm': 'modern', 'allow_unicode': False,
                                             'hexadecimal': True, 'lowercase': True}, 'a') == minimal


class ScriptedModel:
    name = 'scripted-test-model'

    def __init__(self):
        self.turn = 0
        self.evidence_id = None

    def complete(self, messages, tools, *, max_tokens, timeout):
        prior = json.loads(messages[-1]['content']) if messages[-1]['role'] == 'tool' else {}
        self.turn += 1
        if self.turn == 1:
            name, args = 'read_file', {'path': 'slugify/slugify.py', 'start': 12, 'end': 65}
        elif self.turn == 2:
            self.evidence_id = prior['id']
            name, args = 'record_hypothesis', {'summary': 'The modern hexadecimal pattern only recognizes lowercase x.',
                                                'evidence_ids': [self.evidence_id]}
        elif self.turn == 3:
            name, args = 'propose_test', {'text': '&#X41;', 'options': {'algorithm': 'modern'}, 'expected': 'a'}
        elif self.turn == 4:
            assert prior['frozen']
            name, args = 'propose_patch', {'edits': [{'path': 'slugify/slugify.py',
                'old': "if algorithm == 'modern':\n            text = HEX_PATTERN.sub",
                'new': "if algorithm == 'modern':\n            text = text.replace('&#X41;', '&#x41;')\n            text = HEX_PATTERN.sub"}]}
        elif self.turn == 5:
            name, args = 'request_checks', {}
        elif self.turn == 6:
            assert prior['verified'] is False
            assert 'independent' in prior['reason']
            assert all('output' not in check and 'tests' not in check for check in prior['checks'])
            name, args = 'record_hypothesis', {'summary': 'Decode both prefixes generally in modern mode, preserving legacy matching.',
                                                'evidence_ids': [self.evidence_id]}
        elif self.turn == 7:
            name, args = 'propose_patch', {'edits': [
                {'path': 'slugify/slugify.py', 'old': 'HEX_PATTERN = re.compile(',
                 'new': 'MODERN_HEX_PATTERN = re.compile(r"&#[xX]([\\da-fA-F]+);")\nHEX_PATTERN = re.compile('},
                {'path': 'slugify/slugify.py', 'old': 'text = HEX_PATTERN.sub(lambda m: _numeric_reference(m, 16), text)',
                 'new': 'text = MODERN_HEX_PATTERN.sub(lambda m: _numeric_reference(m, 16), text)'}]}
        elif self.turn == 8:
            name, args = 'request_checks', {}
        else:
            raise AssertionError('Agent should stop after successful verification')
        call_id = str(self.turn)
        message = {'role': 'assistant', 'content': None, 'tool_calls': [{'id': call_id, 'type': 'function',
                   'function': {'name': name, 'arguments': json.dumps(args)}}]}
        return ModelReply([ToolCall(call_id, name, args)], 100, message, 75, 25)


def test_autonomous_retry_and_approval(tmp_path, monkeypatch):
    monkeypatch.delenv('FI_API_KEY', raising=False)
    monkeypatch.delenv('FI_SECRET_KEY', raising=False)
    fixture = load_fixture()
    with TestClient(create_app(tmp_path / 'runs.sqlite3', model_factory=ScriptedModel)) as client:
        body = {'fixture_id': fixture['id'], 'report': fixture['report'], 'mode': 'autonomous'}
        run_id = client.post('/runs', json=body, headers={'Idempotency-Key': 'agent'}).json()['id']
        result = wait_for_verdict(client, run_id)
        assert result['state'] == 'awaiting_approval', result['verdict']
        assert result['model'] == 'scripted-test-model'
        phases = [event['phase'] for event in result['events']]
        assert phases.count('candidate') == 2 and phases.count('candidate_rejected') == 1
        assert phases.count('test_frozen') == 1
        assert result['verdict']['regression_source'].startswith('from slugify import slugify')
        assert result['trace']['status'] == 'missing_credentials'
        assert client.post(f'/runs/{run_id}/trace/retry').json()['trace']['status'] == 'missing_credentials'
        assert client.get(f'/runs/{run_id}/patch').status_code == 409
        digest = result['verdict']['digest']
        assert client.post(f'/runs/{run_id}/approve', json={'digest': digest}).status_code == 200
        assert client.get(f'/runs/{run_id}/patch').text == result['candidate_diff']


def test_pending_candidate_is_verified_when_model_budget_runs_out(monkeypatch):
    from agent.repair import Repair
    monkeypatch.delenv('FI_API_KEY', raising=False)
    monkeypatch.delenv('FI_SECRET_KEY', raising=False)
    fixture = load_fixture()
    events = []

    def emit(phase, data):
        events.append(phase)
        if phase == 'candidate':
            repair.token_budget = repair.tokens

    repair = Repair(fixture, fixture['report'], 'budget-test', emit, model=ScriptedModel())
    result = repair.run()
    assert result.verdict.state == 'blocked'
    assert result.verdict.checks[-1].phase == 'independent'
    assert 'candidate_rejected' in events


def test_traceai_spans_have_one_parent():
    journal = TraceJournal('verification-test', 'scripted-test-model', 'repair-v1')
    with journal.step('model.call', 'llm', total_tokens=42):
        pass
    with journal.step('verification.candidate', 'tool', attempt=1):
        pass
    exporter = InMemorySpanExporter()
    result = export_trace(journal.finish('blocked'), exporter=exporter)
    assert result['status'] == 'sent', result
    spans = exporter.get_finished_spans()
    root = next(span for span in spans if span.name == 'patchproof.repair')
    assert len(spans) == 3
    assert all(span.parent.span_id == root.context.span_id for span in spans if span is not root)
    assert result['trace_id'] == f'{root.context.trace_id:032x}'


def test_openai_transport_and_future_agi_http_export(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
    from agent.model import OpenAIModel
    from agent.prompt import TOOLS

    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers['Content-Length']))
            if self.path == '/v1/chat/completions':
                request = json.loads(body)
                requests.append(('model', request))
                response = json.dumps({'id': 'mock', 'object': 'chat.completion', 'created': 1, 'model': 'test-model',
                  'choices': [{'index': 0, 'finish_reason': 'tool_calls', 'message': {'role': 'assistant', 'content': None,
                     'tool_calls': [{'id': 'call-1', 'type': 'function', 'function': {'name': 'list_files',
                                     'arguments': '{"prefix":"slugify/"}'}}]}}],
                  'usage': {'prompt_tokens': 20, 'completion_tokens': 10, 'total_tokens': 30}}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
            else:
                assert self.path == '/tracer/v1/traces'
                assert self.headers['X-Api-Key'] == 'test-key'
                assert self.headers['X-Secret-Key'] == 'test-secret'
                message = ExportTraceServiceRequest.FromString(body)
                requests.append(('trace', message))
                response = b''
                self.send_response(200)
                self.send_header('Content-Type', 'application/x-protobuf')
            self.send_header('Content-Length', str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f'http://127.0.0.1:{server.server_port}'
        monkeypatch.setenv('OPENAI_BASE_URL', base_url + '/v1')
        monkeypatch.setenv('OPENAI_API_KEY', 'test-model-key')
        monkeypatch.setenv('PATCHPROOF_MODEL', 'test-model')
        result = OpenAIModel().complete([{'role': 'user', 'content': 'Inspect the pinned source.'}], TOOLS,
                                        max_tokens=100, timeout=5)
        assert result.calls[0].name == 'list_files' and result.tokens == 30
        assert requests[0][1]['parallel_tool_calls'] is False
        monkeypatch.setenv('FI_BASE_URL', base_url)
        monkeypatch.setenv('FI_TRACES_URL', base_url)
        monkeypatch.setenv('FI_API_KEY', 'test-key')
        monkeypatch.setenv('FI_SECRET_KEY', 'test-secret')
        journal = TraceJournal('http-test', 'test-model', 'repair-v1')
        with journal.step('model.call', 'llm', input_tokens=20, output_tokens=10, total_tokens=30):
            pass
        status = export_trace(journal.finish('blocked'))
        assert status['status'] == 'sent', status
        spans = [span for resource in requests[-1][1].resource_spans for scope in resource.scope_spans for span in scope.spans]
        assert {span.name for span in spans} == {'patchproof.repair', 'model.call'}
        assert status['trace_id'] == spans[0].trace_id.hex()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_faithfulness_scores_cited_text_only():
    import pytest
    pytest.importorskip('fi.evals')
    from evals.score_run import score

    run = {'id': 'score-test', 'model': 'scripted-test-model', 'prompt_version': 'repair-v1',
           'trace': None, 'state': 'blocked', 'verdict': None, 'events': [
               {'phase': 'retrieval', 'data': {'id': 'source-1', 'excerpt': 'Python uses indentation.'}},
               {'phase': 'hypothesis', 'data': {'attempt': 1, 'summary': 'Python uses indentation.',
                                                 'citations': [{'id': 'source-1'}]}},
               {'phase': 'hypothesis', 'data': {'attempt': 2, 'summary': 'Unknown claim.',
                                                 'citations': [{'id': 'missing'}]}}]}
    result = score(run)
    assert result['hypotheses'][0]['score'] == 1.0
    assert result['hypotheses'][1]['status'] == 'unverified_citations'
    assert result['state'] == 'blocked'
