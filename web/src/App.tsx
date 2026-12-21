import { useEffect, useState } from 'react';
import { request, downloadPatch } from './api';
import type { Check, Config, Fixture, Mode, Run, RunEvent } from './types';

const terminal = new Set(['awaiting_approval', 'approved', 'exported', 'blocked', 'incomplete', 'needs_clarification']);
const modes: Record<Mode, string> = {autonomous: 'Autonomous repair', prepared_challenge: 'Prepared challenge', prepared_reference: 'Reference fix', manual_candidate: 'Manual candidate'};
const stateLabels: Record<string, string> = {received:'Queued', baseline:'Baseline', investigation:'Investigating', reproduction:'Reproducing', candidate:'Candidate ready', verification:'Verifying', awaiting_approval:'Awaiting approval', approved:'Approved', exported:'Exported', blocked:'Blocked', incomplete:'Incomplete', needs_clarification:'Needs clarification'};
const phaseLabels: Record<string, string> = {baseline:'Original test suite', reproduction:'Failure reproduction', regression:'Frozen regression test', suite:'Original test suite', independent:'Independent checks', received:'Run received', agent_started:'Agent started', verification:'Verification started', retrieval:'Source inspection', hypothesis:'Hypothesis recorded', test_frozen:'Regression frozen', candidate:'Candidate proposed', candidate_rejected:'Candidate rejected', model_call:'Model decision', tool_rejected:'Tool request rejected', trace:'Trace export', trace_retry:'Trace export retry', awaiting_approval:'Ready for review', blocked:'Verification blocked', incomplete:'Run incomplete', approved:'Approval recorded', exported:'Patch exported', needs_clarification:'Clarification needed'};
const titleFor = (phase: string) => phaseLabels[phase] ?? phase.replaceAll('_', ' ');
const checkLabel = (check: Check) => check.phase === 'reproduction' && check.exit_code === 1 && !check.incomplete && !check.errors.length && !check.skipped.length && check.failures.length === 1 ? 'Failure observed' : check.passed ? 'Passed' : check.incomplete ? 'Incomplete' : 'Failed';
const checkTone = (check: Check) => checkLabel(check) === 'Failure observed' ? 'amber' : check.passed ? 'green' : 'red';
const isCheck = (event: RunEvent): event is RunEvent & {data: Check} => Array.isArray(event.data.command) && Array.isArray(event.data.tests);

function Badge({tone, children}: {tone: string; children: React.ReactNode}) { return <span className={`badge ${tone}`}><i/>{children}</span>; }
function runTone(state: string) { return ['awaiting_approval','approved','exported'].includes(state) ? 'green' : ['blocked','incomplete'].includes(state) ? 'red' : 'amber'; }
function time(value: string) { return new Date(value).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'}); }

function Diff({diff}: {diff: string}) {
  if (!diff) return <div className="empty"><div className="empty-symbol">±</div><strong>No candidate yet</strong><p>The proposed production changes will appear here.</p></div>;
  let old = 0, next = 0;
  const rows = diff.trimEnd().split('\n').map((line, index) => {
    let type = 'context', a: number | undefined, b: number | undefined;
    if (line.startsWith('@@')) {
      const match = line.match(/@@ -(\d+)(?:,\d+)? \+(\d+)/);
      if (match) { old = +match[1]; next = +match[2]; }
      type = 'hunk';
    } else if (/^(diff --git|index |--- |\+\+\+ )/.test(line)) type = 'meta';
    else if (line.startsWith('+')) { b = next++; type = 'addition'; }
    else if (line.startsWith('-')) { a = old++; type = 'deletion'; }
    else { a = old++; b = next++; }
    return <div className={`diff-line ${type}`} key={index}><span>{a}</span><span>{b}</span><code>{line || ' '}</code></div>;
  });
  const additions = diff.split('\n').filter(line => line.startsWith('+') && !line.startsWith('+++')).length;
  const deletions = diff.split('\n').filter(line => line.startsWith('-') && !line.startsWith('---')).length;
  const path = diff.match(/^diff --git a\/\S+ b\/(\S+)/m)?.[1] ?? 'candidate.patch';
  return <div className="diff"><div className="diff-header"><span className="file-icon">⌘</span><code>{path}</code><span className="diff-count"><b>+{additions}</b><b>−{deletions}</b></span></div><div className="diff-body">{rows}</div></div>;
}

function CheckDetail({check}: {check: Check}) {
  return <div className="check-detail"><div className="check-meta"><span>Command</span><code>{check.command.join(' ')}</code><span>Exit code</span><code>{check.exit_code ?? '—'}</code><span>Report digest</span><code className="break">{check.report_digest ?? 'Unavailable'}</code></div>{check.incomplete && <div className="notice danger">{check.incomplete}</div>}<pre>{check.output || 'No command output available.'}</pre></div>;
}

function Checks({checks}: {checks: Check[]}) {
  if (!checks.length) return <div className="empty"><div className="empty-symbol">✓</div><strong>Waiting for checks</strong><p>Command output and test results will appear as jobs complete.</p></div>;
  return <div className="check-list">{checks.map((check, index) => <details className="check" key={`${check.phase}-${index}`}><summary><span className={`check-mark ${checkTone(check)}`}>{checkTone(check) === 'green' ? '✓' : checkTone(check) === 'amber' ? '↘' : '×'}</span><span className="check-title"><strong>{titleFor(check.phase)}</strong><small>{check.tests.length} collected · {check.failures.length} failed · {check.duration.toFixed(2)}s{check.attempt ? ` · attempt ${check.attempt}` : ''}</small></span><Badge tone={checkTone(check)}>{checkLabel(check)}</Badge><span className="chevron">›</span></summary><CheckDetail check={check}/></details>)}</div>;
}

function Activity({events}: {events: RunEvent[]}) {
  if (!events.length) return <div className="activity-empty"><span className="timeline-dot"/><div><strong>Ready for a run</strong><p>Start a repair to see verified steps.</p></div></div>;
  return <div className="timeline">{[...events].reverse().map(event => {
    const data = event.data;
    const tone = isCheck(event) ? checkTone(event.data) : ['blocked','incomplete','candidate_rejected','tool_rejected'].includes(event.phase) ? 'red' : ['awaiting_approval','approved','exported','test_frozen'].includes(event.phase) ? 'green' : '';
    const summary = isCheck(event) ? `${event.data.tests.length} tests · ${checkLabel(event.data)}` : data.summary ?? data.reason ?? data.path ?? (data.status ? data.status.replaceAll('_',' ') : data.turn ? `Turn ${data.turn} · ${data.tokens} tokens` : data.attempt ? `Attempt ${data.attempt}` : data.tool ?? '');
    return <div className="timeline-row" key={event.id}><span className={`timeline-dot ${tone}`}/><div><div className="activity-title"><strong>{titleFor(event.phase)}</strong><time>{time(event.created_at)}</time></div>{summary && <p>{summary}</p>}</div></div>;
  })}</div>;
}

function Investigation({events}: {events: RunEvent[]}) {
  const hypotheses = events.filter(event => event.phase === 'hypothesis');
  const evidence = new Map(events.filter(event => event.phase === 'retrieval' && event.data.id).map(event => [event.data.id!, event.data]));
  const test = events.find(event => event.phase === 'test_frozen');
  if (!hypotheses.length && !test) return <div className="empty"><div className="empty-symbol">⌕</div><strong>No agent investigation</strong><p>Autonomous runs show source citations and the frozen regression here.</p></div>;
  return <div className="investigation">{hypotheses.map(event => <article key={event.id} className="hypothesis"><div className="section-kicker">HYPOTHESIS · ATTEMPT {event.data.attempt ?? 1}</div><p>{event.data.summary}</p>{event.data.citations?.map(citation => <details key={citation.id} className="citation"><summary><code>{citation.path}:{citation.start}–{citation.end}</code><Badge tone="green">Cited range</Badge></summary><pre>{evidence.get(citation.id)?.excerpt ?? 'Range recorded in source evidence'}</pre></details>)}</article>)}{test && <article className="hypothesis"><div className="section-kicker">FROZEN REGRESSION</div><div className="values"><span>Expected <code>{JSON.stringify(test.data.expected)}</code></span><span>Actual <code>{JSON.stringify(test.data.actual)}</code></span></div><pre>{test.data.source}</pre></article>}</div>;
}

export function App() {
  const [fixture,setFixture] = useState<Fixture | null>(null);
  const [config,setConfig] = useState<Config | null>(null);
  const [report,setReport] = useState('');
  const [mode,setMode] = useState<Mode>('autonomous');
  const [manualDiff,setManualDiff] = useState('');
  const [run,setRun] = useState<Run | null>(null);
  const [tab,setTab] = useState<'checks'|'diff'|'investigation'>('checks');
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const [reviewed,setReviewed] = useState(false);
  const [savedId,setSavedId] = useState(() => new URLSearchParams(window.location.search).get('run') ?? localStorage.getItem('patchproof-run'));

  useEffect(() => { Promise.all([request<Fixture[]>('/fixtures'),request<Config>('/config')]).then(([items,settings]) => { setFixture(items[0]); setReport(items[0].report); setConfig(settings); }).catch(err => setError(err.message)); },[]);
  useEffect(() => {
    if (!savedId) return;
    let cancelled = false;
    let timer: number;
    const poll = async () => { try { const result = await request<Run>(`/runs/${savedId}`); if (cancelled) return; setRun(result); if (!terminal.has(result.state)) timer = window.setTimeout(poll,650); } catch (err) { if (!cancelled) setError(err instanceof Error ? err.message : String(err)); } };
    void poll(); return () => { cancelled = true; window.clearTimeout(timer); };
  },[savedId]);
  useEffect(() => { setReviewed(false); },[run?.verdict?.digest]);
  const active = !!run && !terminal.has(run.state);
  const recordedChecks = run?.events.filter(isCheck).map(event => event.data) ?? [];
  const checks = recordedChecks.length ? recordedChecks : run?.verdict?.checks ?? [];
  const completed = checks.filter(check => check.passed || checkLabel(check) === 'Failure observed').length;
  const elapsed = run ? (new Date(run.updated_at).getTime() - new Date(run.created_at).getTime()) / 1000 : 0;
  const canApprove = run?.state === 'awaiting_approval' && !!run.verdict?.digest;
  const canDownload = run?.state === 'approved' || run?.state === 'exported';
  const displayMode = run ? modes[run.mode] : modes[mode];

  async function start() {
    if (!fixture) return;
    setBusy(true); setError(''); setReviewed(false); setTab('checks');
    try { const result = await request<Run>('/runs', {method:'POST',headers:{'Idempotency-Key':crypto.randomUUID()},body:JSON.stringify({fixture_id:fixture.id,report,mode,...(mode === 'manual_candidate' ? {candidate_diff:manualDiff} : {})})}); setRun(result); setSavedId(result.id); localStorage.setItem('patchproof-run',result.id); window.history.replaceState(null,'',`?run=${result.id}`); }
    catch(err) { setError(err instanceof Error ? err.message : String(err)); } finally {setBusy(false);}
  }
  async function approve() {
    if (!run?.verdict?.digest) return;
    setBusy(true); setError(''); try {setRun(await request<Run>(`/runs/${run.id}/approve`, {method:'POST',body:JSON.stringify({digest:run.verdict.digest})}));} catch(err){setError(err instanceof Error ? err.message : String(err));} finally{setBusy(false);}
  }
  async function exportCurrent() {
    if (!run) return;
    setBusy(true); setError(''); try{await downloadPatch(run.id); setRun(await request<Run>(`/runs/${run.id}`));}catch(err){setError(err instanceof Error ? err.message : String(err));}finally{setBusy(false);}
  }
  async function retryTrace() {
    if (!run) return;
    setBusy(true); setError(''); try{setRun(await request<Run>(`/runs/${run.id}/trace/retry`,{method:'POST'}));}catch(err){setError(err instanceof Error ? err.message : String(err));}finally{setBusy(false);}
  }

  return <div className="app">
    <header className="topbar"><div className="brand"><div className="brand-icon"><span>✓</span></div><span>patch<span className="brand-accent">proof</span></span><span className="brand-divider"/><small>Repair workspace</small></div><div className="topbar-right"><span className="local-label"><i/>Local workspace</span><a href="https://github.com/zigma51/PatchProof" target="_blank" rel="noreferrer">Repository ↗</a></div></header>
    <main className="workspace">
      <div className="page-heading"><div><div className="section-kicker">PATCH VERIFICATION</div><h1>Evidence before export.</h1><p>Reproduce a bug, verify the repair, and review the evidence.</p></div><div className="environment"><span className="environment-icon">◇</span><div><strong>Isolated runner</strong><small>Docker · network disabled</small></div></div></div>
      {error && <div role="alert" className="notice danger app-error">{error}<button aria-label="Dismiss error" onClick={() => setError('')}>×</button></div>}
      <div className="layout">
        <aside className="sidebar">
          <section className="card config-card"><div className="card-title"><h2>New run</h2><span className="small-label">Pinned fixture</span></div><div className="fixture"><div className="repo-avatar">Py</div><div><strong>python-slugify</strong><a href={fixture?.report_url ?? '#'} target="_blank" rel="noreferrer">Historical repair · PR #195 ↗</a></div></div><div className="revision"><span>Revision</span><code>{fixture?.revision.slice(0,12) ?? 'Loading…'}</code><span className="license">MIT</span></div><label htmlFor="report">Bug report</label><textarea id="report" value={report} onChange={e=>setReport(e.target.value)} disabled={active || busy} rows={5}/><label htmlFor="mode">Run mode</label><select id="mode" value={mode} onChange={event=>setMode(event.target.value as Mode)} disabled={active || busy}>{Object.entries(modes).map(([key,value])=><option key={key} value={key}>{value}</option>)}</select>{mode === 'manual_candidate' && <><label htmlFor="diff">Unified patch</label><textarea id="diff" className="mono" rows={5} value={manualDiff} onChange={e=>setManualDiff(e.target.value)} disabled={active || busy}/></>}{mode === 'autonomous' && config && !config.model_configured && <p className="field-note">Model key required for a live run. Prepared examples remain available.</p>}{mode !== 'autonomous' && mode !== 'manual_candidate' && <p className="field-note">Prepared example with real verification jobs.</p>}<button className="primary start" onClick={start} disabled={!fixture || !report.trim() || active || busy || (mode === 'manual_candidate' && !manualDiff.trim())}><span>{active ? 'Run in progress' : busy ? 'Starting…' : 'Start verification'}</span><span>{active ? '…' : '→'}</span></button></section>
          <section className="card activity-card"><div className="card-title"><h2>Activity</h2>{active && <Badge tone="amber">Live</Badge>}</div><Activity events={run?.events ?? []}/></section>
        </aside>
        <section className="main-panel">
          <section className="card overview"><div className="overview-top"><div><div className="run-mode">{displayMode}{run?.mode !== 'autonomous' && run ? <span className="prepared">{run.mode === 'manual_candidate' ? 'MANUAL' : 'PREPARED'}</span> : null}</div><h2>{run ? `Run ${run.id.slice(0,8)}` : 'Review workspace'}</h2><p>{run?.reason ?? (active ? 'Checks are running against the pinned revision.' : 'Start a run to inspect the repair and its verification results.')}</p></div><Badge tone={run ? runTone(run.state) : 'neutral'}>{run ? stateLabels[run.state] ?? run.state : 'Ready'}</Badge></div><div className="metrics"><div><span>Verification phases</span><strong>{checks.length ? `${completed}/${checks.length}` : '—'}</strong><small>Recorded results</small></div><div><span>Tests in original suite</span><strong>{checks.find(check => check.phase === 'baseline')?.tests.length ?? '—'}</strong><small>Pinned baseline</small></div><div><span>Run duration</span><strong>{run ? `${elapsed.toFixed(1)}s` : '—'}</strong><small>{active ? 'In progress' : 'Elapsed time'}</small></div></div></section>
          <section className="card evidence"><div className="card-title evidence-title"><div><h2>Verification evidence</h2><p>Inspect test output, the candidate diff and source citations.</p></div></div><div className="tabs" role="tablist" aria-label="Evidence"><button role="tab" aria-selected={tab==='checks'} onClick={()=>setTab('checks')}>Checks <span>{checks.length}</span></button><button role="tab" aria-selected={tab==='diff'} onClick={()=>setTab('diff')}>Patch diff</button><button role="tab" aria-selected={tab==='investigation'} onClick={()=>setTab('investigation')}>Investigation</button></div><div role="tabpanel" className="tab-content">{tab==='checks' ? <Checks checks={checks}/> : tab==='diff' ? <Diff diff={run?.candidate_diff ?? ''}/> : <Investigation events={run?.events ?? []}/>}</div></section>
          <section className="card approval"><div className="approval-main"><div className={`approval-icon ${run && runTone(run.state)==='red'?'blocked':''}`}>{run && runTone(run.state)==='red' ? '×' : '✓'}</div><div><h2>{canDownload?'Patch approved':canApprove?'Ready for human review':run?.state==='blocked'?'Export blocked':'Approval required'}</h2><p>{canDownload?'The tested patch is available for local download.':canApprove?'Confirm the reviewed evidence and approve this exact candidate.':run?.reason ?? 'Only a verified and explicitly approved candidate can be exported.'}</p></div></div>{canApprove && <label className="reviewed"><input type="checkbox" checked={reviewed} onChange={e=>setReviewed(e.target.checked)}/>I reviewed the patch and test evidence.</label>}{run?.verdict?.digest && <div className="digest"><span>Verified digest</span><code title={run.verdict.digest}>{run.verdict.digest}</code></div>}<div className="approval-actions"><button className="secondary" disabled={!canApprove || !reviewed || busy} onClick={approve}>Approve patch</button><button className="primary" disabled={!canDownload || busy} onClick={exportCurrent}>Download patch <span>↓</span></button></div></section>
          <section className="card trace-card"><div className="trace-heading"><div className="trace-logo">✳</div><div><h2>Future AGI traces</h2><p>{run?.trace ? `Trace export · ${run.trace.status.replaceAll('_',' ')}` : config?.trace_configured ? 'Tracing configured' : 'Connect Future AGI credentials to export agent traces.'}</p></div></div>{run?.trace?.trace_id && <code className="trace-id">{run.trace.trace_id}</code>}{run?.trace?.retryable && <button className="secondary" onClick={retryTrace} disabled={busy}>Retry export ↻</button>}<a href={config?.trace_dashboard_url ?? "https://app.futureagi.com"} target="_blank" rel="noreferrer">Open Observe ↗</a></section>
        </section>
      </div>
      <footer><span>PatchProof · Local verification</span><span>Every verdict is tied to its evidence.</span></footer>
    </main>
  </div>;
}
