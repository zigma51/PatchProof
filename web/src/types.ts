export type Mode = 'autonomous' | 'prepared_challenge' | 'prepared_reference' | 'manual_candidate';
export interface Fixture { id: string; repository: string; report_url: string; revision: string; report: string; license: string }
export interface Config { model: string; model_configured: boolean; trace_configured: boolean; trace_dashboard_url: string }
export interface Check { phase: string; command: string[]; exit_code: number | null; duration: number; output: string; tests: string[]; failures: string[]; skipped: string[]; errors: string[]; incomplete: string | null; passed: boolean; report_digest: string | null; attempt?: number }
export interface Citation { id: string; path: string; start: number; end: number }
export interface EventData { mode?: Mode; summary?: string; citations?: Citation[]; reason?: string; source?: string; expected?: string; actual?: string; diff?: string; attempt?: number; id?: string; path?: string; start?: number; end?: number; excerpt?: string; status?: string; trace_id?: string; model?: string; tokens?: number; turn?: number; total_tokens?: number; tool?: string; count?: number }
export interface RunEvent { id: number; phase: string; data: EventData & Partial<Check>; created_at: string }
export interface Trace { status: string; trace_id: string | null; retryable: boolean; reason?: string }
export interface Verdict { state: string; reason: string; digest: string | null; checks: Check[]; image: string | null; fingerprint: string | null; regression_source: string | null }
export interface Run { id: string; fixture_id: string; report: string; candidate_diff: string; revision: string; mode: Mode; state: string; reason: string | null; model: string | null; prompt_version: string | null; trace: Trace | null; verdict: Verdict | null; events: RunEvent[]; created_at: string; updated_at: string }
