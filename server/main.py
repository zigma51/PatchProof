"""Local API for autonomous repair, manual verification, review and export."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
import os
from threading import Lock
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from agent.model import configured_model, model_configured
from agent.repair import Repair
from agent.tracing import export_trace, trace_configured
from evals.verify_demo import candidates
from runner.fixture import LOCAL, load_fixture
from runner.verdict import Verdict, verify
from server.store import Conflict, Store


class RunRequest(BaseModel):
    fixture_id: str
    report: str = Field(min_length=1, max_length=10000)
    candidate_diff: str | None = Field(default=None, min_length=1, max_length=100000)
    mode: Literal['autonomous', 'manual_candidate', 'prepared_challenge', 'prepared_reference'] | None = None


class ApprovalRequest(BaseModel):
    digest: str = Field(pattern=r'^[a-f0-9]{64}$')


def create_app(database: Path = LOCAL / 'runs.sqlite3', *, model_factory=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(database)
        app.state.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='patchproof')
        try:
            yield
        finally:
            app.state.worker.shutdown(wait=True, cancel_futures=True)

    app = FastAPI(title='PatchProof', lifespan=lifespan)
    trace_lock = Lock()

    def get_run(run_id):
        try:
            return app.state.store.get(run_id)
        except KeyError:
            raise HTTPException(404, 'Run not found') from None

    def run_candidate(run_id, fixture, diff, report, mode):
        store = app.state.store
        repair = None
        try:
            autonomous = mode == 'autonomous'
            store.start(run_id, autonomous=autonomous)
            if autonomous:
                repair = Repair(fixture, report, run_id, lambda phase, data: store.record_agent_event(run_id, phase, data),
                                model=model_factory() if model_factory else None).run()
                verdict = repair.verdict
            else:
                verdict = verify(fixture, diff, on_check=lambda check: store.record(run_id, check))
        except Exception as error:
            verdict = Verdict('incomplete', str(error), [])
        store.finish(run_id, verdict, repair)

    @app.get('/fixtures')
    def fixtures():
        fixture = load_fixture()
        return [{key: fixture[key] for key in ('id', 'repository', 'report_url', 'revision', 'report', 'license')}]

    @app.get('/config')
    def config():
        return {'model': configured_model(), 'model_configured': model_configured() or model_factory is not None,
                'trace_configured': trace_configured(),
                'trace_dashboard_url': os.getenv('FI_DASHBOARD_URL', 'https://app.futureagi.com')}

    @app.post('/runs', status_code=202)
    def create_run(request: RunRequest, idempotency_key: str = Header(min_length=1, max_length=200)):
        try:
            fixture = load_fixture(request.fixture_id)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        mode = request.mode or ('manual_candidate' if request.candidate_diff is not None else 'autonomous')
        if mode != 'autonomous' and request.report.strip() != fixture['report']:
            raise HTTPException(422, 'Manual verification supports the pinned historical report')
        if mode == 'manual_candidate' and request.candidate_diff is None:
            raise HTTPException(422, 'Manual verification requires a candidate diff')
        if mode != 'manual_candidate' and request.candidate_diff is not None:
            raise HTTPException(422, 'Only manual verification accepts a supplied candidate diff')
        diff = request.candidate_diff
        if mode in ('prepared_challenge', 'prepared_reference'):
            diff = candidates(fixture)['narrow_challenge' if mode == 'prepared_challenge' else 'reference']
        try:
            run_id, created = app.state.store.create(idempotency_key, fixture, request.report, diff, mode)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None
        if created:
            app.state.worker.submit(run_candidate, run_id, fixture, diff, request.report, mode)
        return get_run(run_id)

    @app.get('/runs/{run_id}')
    def read_run(run_id: str):
        return get_run(run_id)

    @app.post('/runs/{run_id}/trace/retry')
    def retry_trace(run_id: str):
        try:
            with trace_lock:
                journal = app.state.store.trace_journal(run_id)
                app.state.store.update_trace(run_id, export_trace(journal, retry=True))
        except KeyError:
            raise HTTPException(404, 'Run not found') from None
        except Conflict as error:
            raise HTTPException(409, str(error)) from None
        return get_run(run_id)

    @app.post('/runs/{run_id}/approve')
    def approve(run_id: str, request: ApprovalRequest):
        try:
            app.state.store.approve(run_id, request.digest)
        except KeyError:
            raise HTTPException(404, 'Run not found') from None
        except (Conflict, RuntimeError) as error:
            raise HTTPException(409, str(error)) from None
        return get_run(run_id)

    @app.get('/runs/{run_id}/patch', response_class=PlainTextResponse)
    def patch(run_id: str):
        try:
            diff = app.state.store.export(run_id)
        except KeyError:
            raise HTTPException(404, 'Run not found') from None
        except (Conflict, RuntimeError) as error:
            raise HTTPException(409, str(error)) from None
        return PlainTextResponse(diff, headers={'Content-Disposition': f'attachment; filename="patchproof-{run_id}.patch"'})

    return app


app = create_app()
