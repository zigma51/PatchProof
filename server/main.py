"""First API slice: submit a candidate, poll evidence, explicitly approve, export."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from runner.fixture import LOCAL, load_fixture
from runner.verdict import Verdict, verify
from server.store import Conflict, Store


class RunRequest(BaseModel):
    fixture_id: str
    report: str = Field(min_length=1, max_length=10000)
    candidate_diff: str = Field(min_length=1, max_length=100000)


class ApprovalRequest(BaseModel):
    digest: str = Field(pattern=r'^[a-f0-9]{64}$')


def create_app(database: Path = LOCAL / 'runs.sqlite3') -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(database)
        app.state.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='patchproof')
        try:
            yield
        finally:
            app.state.worker.shutdown(wait=True, cancel_futures=True)

    app = FastAPI(title='PatchProof', lifespan=lifespan)

    def get_run(run_id):
        try:
            return app.state.store.get(run_id)
        except KeyError:
            raise HTTPException(404, 'Run not found') from None

    def run_candidate(run_id, fixture, diff):
        store = app.state.store
        try:
            store.start(run_id)
            verdict = verify(fixture, diff, on_check=lambda check: store.record(run_id, check))
        except Exception as error:
            verdict = Verdict('incomplete', str(error), [])
        store.finish(run_id, verdict)

    @app.get('/fixtures')
    def fixtures():
        fixture = load_fixture()
        return [{key: fixture[key] for key in ('id', 'repository', 'report_url', 'revision', 'report', 'license')}]

    @app.post('/runs', status_code=202)
    def create_run(request: RunRequest, idempotency_key: str = Header(min_length=1, max_length=200)):
        try:
            fixture = load_fixture(request.fixture_id)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        if request.report.strip() != fixture['report']:
            raise HTTPException(422, 'Manual verification supports the pinned historical report')
        try:
            run_id, created = app.state.store.create(idempotency_key, fixture, request.report, request.candidate_diff)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None
        if created:
            app.state.worker.submit(run_candidate, run_id, fixture, request.candidate_diff)
        return get_run(run_id)

    @app.get('/runs/{run_id}')
    def read_run(run_id: str):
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
