# PatchProof | Implementation plan

Future AGI Hacks • Track 02 • Engineering at enterprise scale • 20 December 2026

**Can a maintainer trust this particular fix?** Give PatchProof a Python bug report and a pinned checkout. It returns a reviewable diff, the test that reproduced the failure, and the exact checks that passed or blocked release. The maintainer decides whether to export the patch. This is the design milestone. All performance figures below are targets.

## The first demo

Start with a real historical issue in a small, permissively licensed Python library. Try python-slugify first, then more-itertools. Confirm the license, issue URL, parent commit, expected output and offline test time before choosing. Use a public example with an edge case such as preserving an empty input while fixing Unicode handling. That example is illustrative until reproduced.

1. Show the original report and run the pinned repository's existing tests. Require a clean baseline.
2. Let the agent inspect source, propose a hypothesis with file and line references, then write a regression test. Show the expected and actual values on the original revision.
3. Challenge the verifier with a clearly labelled, deliberately incomplete patch that satisfies the new example but breaks another input. Show the failing check and disabled export.
4. Run the agent's own fix on a fresh copy. Show the same test turning green, the original suite and independent cases passing, and the diff. Approve a local export.
5. Open the matching Future AGI trace. Show a real failure found during development, the change it motivated, and the measured retest.

Keep the prepared challenge separate from autonomous results. If the agent fails live, show its evidence and blocked state. Never count a replay as a live run.

## What earns points

| Official criterion | Evidence to collect | Release check |
|---|---|---|
| Real value · 25% | Ask two Python maintainers to review a patch with and without the report. Record time, errors spotted and what they still want to check. | Publish anonymized observations with permission and sample size. |
| Works live · 25% | Fresh setup, issue to downloadable patch, visible command output | Three consecutive complete runs on the demo machine. Target under 90 seconds each. |
| Catches mistakes · 25% | Wrong fixes, missing evidence, test tampering and timeout challenges | Zero false approvals across the frozen negative cases. Show the denominator. |
| Agent design · 25% | Tool decisions, rejected hypothesis, bounded retry, approval event | A failed check changes the next action. Approval binds to the tested diff. |
| Future AGI · +10 | Step trace, scored dataset and before/after example | Include screenshots and demonstrate both tracing and evaluation. |

## Architecture and ownership

Keep the first version local and single-user. Store all source, fixtures, plans, run data and submission assets under this repository. Keep credentials, local checkouts and raw traces out of Git.

- **web/** — React, TypeScript and Vite. One screen with issue and revision, progress timeline, unified diff, test evidence and approval. Each result links to its command and output. Use text labels alongside status colors.
- **server/** — Python, FastAPI and SQLite. POST /runs accepts a fixture ID and report. GET /runs/{id} returns state and ordered events. POST /runs/{id}/approve requires the reviewed digest. GET /runs/{id}/patch returns the approved artifact. Start with polling. Allow one active worker.
- **agent/** — Python model client with structured tool calls. Tools list files, read bounded line ranges, search, propose a test, propose a diff and request checks. Keep hypotheses, evidence IDs and failed attempts in run memory. Cap at two patch attempts and a configurable time and token budget.
- **runner/** — Disposable Docker jobs for allowlisted repositories. Prepare locked dependencies in advance. Execute without network, secrets, host checkout mounts or Docker socket. Use a non-root user, bounded CPU, memory, output and wall time. Only the host chooses commands. Destroy jobs on exit.
- **evals/** — Versioned case manifest, independent assertions and scoring scripts. Hold reference fixes and hidden checks outside the agent workspace.
- **submission/** — Demo script, sanitized screenshots, video and submission copy. **.local/** holds ignored databases, checkout snapshots, logs and generated patches.

### Run contract

Persist run ID, base revision, model and prompt versions, environment image digest, trace ID, state and timestamps. Each check records phase, command, exit status, collection count, duration, output location and artifact digest. Append events transactionally. A repeated request with the same idempotency key returns the same run. Mark interrupted jobs incomplete on restart.

Received → baseline → investigation → reproduction → candidate → verification → awaiting approval → exported. A failed candidate can return to investigation once. Ambiguous requirements go to needs clarification. Broken environments, unverifiable results and exhausted budgets stop with a reason.

The model proposes actions. The host decides the verdict from recorded checks. Enforce all of the following before enabling approval.

- Baseline passes and collects tests. The new assertion fails on the original for the reported reason. Import errors, missing dependencies and empty collections are inconclusive.
- Freeze the regression test before generating the fix. Allow production code edits only in designated paths. Reject modifications to tests, fixtures, dependencies, configuration or links outside the checkout.
- Reapply the diff to a clean snapshot. Run the frozen test, unchanged suite and independent checks. Reject unexpected skips, reduced test counts, timeouts and incomplete reports.
- Verify cited file ranges and check IDs exist. Show unsupported claims as unverified. Invalidate approval if the base, test, environment or diff changes. Export only the tested patch. No remote writes in version one.

## Evaluation protocol

Freeze 12 cases before prompt tuning. Use six reproducible historical bugs, two ambiguous or already-fixed reports and four deliberately bad candidate patches. Include a special-case workaround, unrelated regression, test edit and a timeout. Split each category evenly between development and holdout. Record provenance and expected decisions. A historical solution may be familiar to a model, so add independent input variants and disclose that limitation.

Compare a single model pass with the full agent on identical snapshots and model settings. Use the same independent checker for both. Run the holdout after freezing the prompt. Report raw counts by category, verified repairs out of solvable reports, incorrect approvals out of invalid candidates, appropriate abstentions, median runtime and cost per run. Count infrastructure failures separately and include them in total attempts. Target four of six repairs and both abstentions. Report actual results even if below target.

Instrument from the first model call with Future AGI traceAI. Nest retrieval, hypothesis, test generation, patch generation and verification under one run. Send sanitized excerpts only. Use ai-evaluation for faithfulness against cited evidence and score deterministic verdicts separately. Save the failed example, trace ID, prompt change and rerun result. A missing trace must be visible and retryable independently of the patch run.

## Build calendar · IST

| Date | Deliverable | Exit test |
|---|---|---|
| Dec 20–21 | Register, validate the first historical issue, confirm Docker and model access, record baseline | A clean checkout passes, the reproduction fails, the upstream fix passes. |
| Dec 22–23 | Build runner and verdict engine before the UI | A valid patch passes and a misleading patch is blocked from export. |
| Dec 24–26 | Add agent tools, traceAI, bounded retries and evidence storage | Complete a live terminal run without access to the reference fix. |
| Dec 27–29 | Connect the review UI and approval workflow. Collect maintainer feedback. | A reviewer can inspect a failure, approve a good patch and apply it to a clean copy. |
| Dec 30–31 | Freeze evaluation cases, run development set, confirm registration | Save first scored report and trace-driven change. Registration closes Dec 31 at 11:59 PM. |
| Jan 1–3 | Freeze prompt, run holdout and rehearse | Publish counts, limitations and timings. Repeat the live flow three times. |
| Jan 4–5 | Test fresh setup, sanitize repository, record video | Another person can follow setup and reproduce the main result. |
| Jan 6 | Target submission through Spaces | Verify public links signed out and retain submission receipt. |
| Jan 7, 2027 | Deadline buffer until 11:59 PM | Confirm accepted submission. Prepare for Jan 9–10 mentoring and Jan 16 final. |

If behind by Dec 26, cut repository breadth, live GitHub imports and UI polish first. Retain one real repository, independent checks, visible refusal, trace and approval. If model latency is high, prebuild dependencies and reduce retrieved context. Keep a labelled recording for outages.

## Submission package

Record a 150-second demo. Spend 15 seconds on the maintainer's decision, 30 on reproduction, 25 on the rejected candidate, 45 on live repair and approval, 25 on traces and evaluation, and 10 on measured value and limitations. Show elapsed time for edited waits.

Before publication include a public GitHub README with exact setup, track, stack, license attribution, problem, limitations and one paragraph explaining hallucination controls. Add the 2–3 minute video, trace and evaluation screenshots, dataset manifest and results. Confirm publication and registration with the owner.

## References

- [Official event and registration](https://spaces.geekroom.co.in/hackathons/future-agi-hacks)
- [Participant guide, especially pages 4 and 6](https://spaces.geekroom.co.in/images/programs/future-agi-hacks/participant-guide.pdf)
- [Future AGI documentation](https://docs.futureagi.com/) · [traceAI](https://github.com/future-agi/traceAI) · [ai-evaluation](https://github.com/future-agi/ai-evaluation)
- [Graft Hacks](https://spaces.geekroom.co.in/hackathons/graft-hacks) releases its problems January 15. Select a separate project then.

## Implementation progress

The first historical fixture uses [python-slugify PR #195](https://github.com/un33k/python-slugify/pull/195), which fixes uppercase hexadecimal character references in the modern slugification algorithm. Its MIT-licensed parent revision, report, and independent checks are pinned in `evals/fixtures/slugify-uppercase-hex/manifest.json`.

### Local setup

Requires Python 3.12 or newer, Git, Node.js 20.19+ or 22.12+, and a running Docker daemon. Initial preparation downloads a public repository and locked test dependencies. Subsequent Docker checks run without network access.

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r server/requirements.txt -r agent/requirements.txt pytest httpx
python -m runner.fixture
python -m evals.verify_demo
python -m pytest tests -q
```

For autonomous repair, copy `.env.example` to `.env` and fill in your model key and model name. Obtain model credentials from [OpenAI API Keys](https://platform.openai.com/api-keys) and trace credentials from [Future AGI API Keys](https://app.futureagi.com/dashboard/keys). Future AGI displays the secret key only when it is created. Keep `.env` local and restrict its permissions to your account. For an OpenAI-compatible endpoint set `OPENAI_BASE_URL` and the corresponding `PATCHPROOF_MODEL`. The model must support Chat Completions function tools and report token usage.

```sh
chmod 600 .env
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

In a second terminal:

```sh
cd web
npm ci
npm run dev
```

Open <http://127.0.0.1:5173> for the review workspace. Interactive backend documentation is at <http://127.0.0.1:8000/docs>. Use the prepared challenge to demonstrate a real blocked verification, or the prepared reference fix to review and download the known upstream production diff. Both are labelled prepared. Autonomous repair requires a model connection and has at most two production patch attempts, 16 model calls, a 150-second default time budget and a configurable token budget. The pinned case's model-generated assertion is rendered by the host and frozen before patch generation. Independent check inputs and reference revisions are never exposed through the model's tools.

The same autonomous workflow is available from the terminal while the API is running:

```sh
python -m agent
```

The run is persisted in SQLite. Review and approval are always explicit. `GET /fixtures` returns the pinned report. Submit `POST /runs` with `fixture_id`, `report`, `mode` (`autonomous`, `prepared_challenge`, `prepared_reference`, or `manual_candidate`), and an `Idempotency-Key` header. Manual candidates also require `candidate_diff`. Poll `GET /runs/{id}`, review the candidate and recorded evidence, then submit its `verdict.digest` to `POST /runs/{id}/approve`. `GET /runs/{id}/patch` downloads the approved artifact. `POST /runs/{id}/trace/retry` retries only a failed or unconfigured trace export.

### Future AGI

Set `FI_API_KEY`, `FI_SECRET_KEY`, and optionally `FI_PROJECT_NAME` before starting the API. The agent records step timings, tool names, check counts, model name and token usage in a local trace journal, then sends the completed trace with the traceAI SDK. Raw model prompts, output, source excerpts, patches and independent test output stay out of exported traces. Traces are visible in [Future AGI Observe](https://app.futureagi.com). A missing or failed trace is visible and retryable without repeating any verification.

If using the [official self-hosted Future AGI stack](https://docs.futureagi.com/docs/self-hosting/docker-compose), configure its API, OTLP HTTP collector, and dashboard URLs separately through `FI_BASE_URL`, `FI_TRACES_URL`, and `FI_DASHBOARD_URL`. Use the API key and secret generated by your local instance. The collector can listen on a different port than the Future AGI API.

For source-citation faithfulness evaluation, install the compatible evaluation SDK and pass the completed autonomous run ID:

```sh
pip install -r evals/requirements.txt
python -m evals.score_run <run-id>
```

This uses the local Future AGI faithfulness metric (approximate word-overlap scoring without optional NLI dependencies). It saves the results alongside deterministic verification counts under `.local/evaluation/`. The metric is advisory and cannot authorize a patch.

### Current verification status

The prepared demo and backend integration tests exercise the pinned 105-test baseline, a reproduced failure, a seven-case independent suite, candidate rejection, digest-bound approval and patch export. The autonomous control loop is tested with a scripted function-calling model that proposes a deliberately narrow first patch and then repairs it. The model transport and traceAI exporter can also be tested against a local HTTP endpoint. These are integration tests and prepared workflows. A live model repair and delivery to the Future AGI dashboard require actual credentials. The full 12-case development/holdout dataset and adversarial report-integrity checks remain future milestones.

`.local/` holds the reference checkout, generated evidence, patch artifacts, databases, screenshots and trace journals. The initial fixture's independent cases run using pytest inside disposable containers; this verifier does not yet provide a tamper-resistant verdict against intentionally hostile Python code.
