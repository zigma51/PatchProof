"""Record sanitized run spans locally and export them through traceAI."""

import os
import time
from contextlib import contextmanager


class TraceJournal:
    def __init__(self, run_id, model, prompt_version):
        self.run_id = run_id
        self.model = model
        self.prompt_version = prompt_version
        self.started = time.time_ns()
        self.steps = []

    @contextmanager
    def step(self, name, kind='tool', **attributes):
        entry = {'name': name, 'kind': kind, 'started': time.time_ns(), 'attributes': attributes}
        self.steps.append(entry)
        try:
            yield attributes
        except Exception:
            attributes['outcome'] = 'error'
            raise
        finally:
            entry['ended'] = time.time_ns()

    def finish(self, state):
        return {'run_id': self.run_id, 'model': self.model, 'prompt_version': self.prompt_version,
                'started': self.started, 'ended': time.time_ns(), 'state': state, 'steps': self.steps}


def trace_configured():
    return bool(os.getenv('FI_API_KEY') and os.getenv('FI_SECRET_KEY'))


def export_trace(journal: dict, *, retry=False, exporter=None) -> dict:
    """Export real recorded timings; a retry sends a new trace linked to the original run."""
    if exporter is None and not trace_configured():
        return {'status': 'missing_credentials', 'trace_id': None, 'retryable': True}
    provider = None
    trace_id = None
    try:
        from fi_instrumentation import FITracer, register
        from fi_instrumentation.fi_types import ProjectType, SpanAttributes
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

        class TrackingExporter(SpanExporter):
            def __init__(self, delegate):
                self.delegate = delegate
                self.results = []
                self.count = 0

            def export(self, spans):
                result = self.delegate.export(spans)
                self.results.append(result)
                self.count += len(spans)
                return result

            def shutdown(self):
                self.delegate.shutdown()

            def force_flush(self, timeout_millis=30000):
                return self.delegate.force_flush(timeout_millis)

        if exporter is None:
            base = (os.getenv('FI_TRACES_URL') or os.getenv('FI_BASE_URL', 'https://api.futureagi.com')).rstrip('/')
            exporter = OTLPSpanExporter(endpoint=base + '/tracer/v1/traces', timeout=8, headers={
                'X-Api-Key': os.environ['FI_API_KEY'], 'X-Secret-Key': os.environ['FI_SECRET_KEY']})
        tracking = TrackingExporter(exporter)
        provider = register(project_type=ProjectType.OBSERVE, project_name=os.getenv('FI_PROJECT_NAME', 'PatchProof'),
                            span_exporter=tracking, batch=True, verbose=False, set_global_tracer_provider=False)
        tracer = FITracer(provider.get_tracer('patchproof'))
        from opentelemetry import trace
        root = tracer.start_span('patchproof.repair', fi_span_kind='agent', start_time=journal['started'],
                                 record_exception=False, set_status_on_exception=False)
        trace_id = f'{root.get_span_context().trace_id:032x}'
        root.set_attributes({'patchproof.run_id': journal['run_id'], 'patchproof.model': journal['model'],
                             'patchproof.prompt_version': journal['prompt_version'], 'patchproof.state': journal['state'],
                             'patchproof.retry_export': retry})
        with trace.use_span(root, end_on_exit=False):
            for step in journal['steps']:
                span = tracer.start_span(step['name'], fi_span_kind=step['kind'], start_time=step['started'],
                                         record_exception=False, set_status_on_exception=False)
                span.set_attributes({f'patchproof.{key}': value for key, value in step['attributes'].items()
                                     if isinstance(value, (str, int, float, bool))})
                if step['kind'] == 'llm':
                    attributes = step['attributes']
                    span.set_attributes({SpanAttributes.GEN_AI_REQUEST_MODEL: journal['model'],
                                         SpanAttributes.GEN_AI_OPERATION_NAME: 'chat',
                                         **{target: attributes[source] for source, target in (
                                             ('input_tokens', SpanAttributes.GEN_AI_USAGE_INPUT_TOKENS),
                                             ('output_tokens', SpanAttributes.GEN_AI_USAGE_OUTPUT_TOKENS),
                                             ('total_tokens', SpanAttributes.GEN_AI_USAGE_TOTAL_TOKENS)) if source in attributes}})
                span.end(end_time=step['ended'])
        root.end(end_time=journal['ended'])
        flushed = provider.force_flush(timeout_millis=12000)
        accepted = (flushed and tracking.count == len(journal['steps']) + 1 and tracking.results
                    and all(result == SpanExportResult.SUCCESS for result in tracking.results))
        return {'status': 'sent' if accepted else 'export_failed', 'trace_id': trace_id, 'retryable': not accepted}
    except Exception as error:
        return {'status': 'export_failed', 'trace_id': trace_id, 'retryable': True,
                'reason': type(error).__name__}
    finally:
        if provider is not None:
            try:
                provider.shutdown()
            except Exception:
                pass
