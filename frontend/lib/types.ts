// Response shapes of the Ballast API (subset used by the UI).

export interface QuotaSnapshot {
  deployment: string;
  limits: { rpm: number; rpd: number; tpm: number; tpd: number };
  remaining: { rpm: number; rpd: number; tpm: number; tpd: number };
  headroom: { rpm: number; rpd: number; tpm: number; tpd: number };
  cooldown_s: number;
  rate_limited_count: number;
  source: string;
}

export interface DeploymentState {
  id: string;
  provider: string;
  model: string;
  tier: string;
  available: boolean;
  reason: string;
  quota: QuotaSnapshot;
}

export interface BreakerState {
  provider: string;
  state: "closed" | "open" | "half_open";
  consecutive_failures: number;
  reopen_in_s: number;
  last_error: string;
}

export interface CanaryArm {
  version: string;
  n: number;
  passed: number;
  errors: number;
  requests: number;
  p95_latency_ms: number | null;
  pass_rate: number | null;
}

export interface CanaryAnalysis {
  prompt: string;
  stable: CanaryArm;
  canary: CanaryArm;
  weight: number;
  p_canary_worse: number;
  p_canary_not_worse: number;
  decision: string;
  reason: string;
  analysed_at: string;
}

export interface LiveState {
  mode: "mock" | "live";
  price_version: string;
  gateway: { mode: string; degradation_level: number; deployments: DeploymentState[]; breakers: BreakerState[] };
  degradation: {
    level: number;
    name: string;
    override: number | null;
    reasons: string[];
    semantic_threshold: number;
    judge_paused: boolean;
  };
  cache: Record<string, number>;
  eval_worker: Record<string, number | boolean>;
  chaos: Record<string, { error_rate: number; extra_latency_ms: number; outage: boolean; force_rate_limit: boolean }>;
  control_loop: { ticks: number; last_tick_at: number | null; last_duration_ms: number; interval_s: number };
  rollouts: Record<string, { id: string; stable: string; canary: string; weight: number; analysis: CanaryAnalysis | null }>;
}

export interface SeriesPoint {
  t: string;
  requests: number;
  errors: number;
  cache_hits: number;
  blocked: number;
  p95_ms: number | null;
  cost_usd: number;
  groundedness_rate: number | null;
}

export interface Overview {
  window: string;
  bucket_seconds: number;
  kpis: {
    requests: number;
    errors: number;
    degraded: number;
    blocked: number;
    cache_hit_rate: number;
    p50_latency_ms: number | null;
    p95_latency_ms: number | null;
    p95_generated_ms: number | null;
    p50_cache_hit_ms: number | null;
    avg_ttft_ms: number | null;
    spend_usd: number;
    llm_calls: number;
    rate_limited_calls: number;
    cost_saved_usd: number;
    groundedness_rate: number | null;
    avg_groundedness: number | null;
    abstain_rate: number;
    fallback_rate: number;
    feedback_up: number;
    feedback_down: number;
    prompt_cache_share: number;
    tokens: { input: number; cached: number; output: number };
  };
  series: SeriesPoint[];
}

export interface TraceRow {
  id: string;
  created_at: string;
  route: string;
  status: string;
  query_text: string;
  latency_ms: number;
  ttft_ms: number | null;
  model: string | null;
  deployment: string | null;
  provider: string | null;
  prompt_version: string | null;
  canary: boolean;
  cache_status: string;
  cost_usd: number;
  cost_saved_usd: number;
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
  groundedness: number | null;
  grounded: boolean | null;
  abstained: boolean;
  fallback_used: boolean;
  complexity: number | null;
  attempts: number;
  degradation_level: number;
  guardrail_flags: string[];
  retrieval_top_score: number | null;
  feedback: number | null;
  judge_score: number | null;
  answer_text?: string;
  citations?: Citation[];
  error_type?: string | null;
}

export interface SpanRow {
  span_id: string;
  trace_id: string;
  parent_id: string | null;
  name: string;
  start_time: string;
  end_time: string;
  duration_ms: number;
  status: string;
  attributes: Record<string, unknown>;
  events: { name: string; time: string; attributes: Record<string, unknown> }[];
}

export interface LLMCallRow {
  id: string;
  purpose: string;
  deployment: string;
  model: string;
  status: string;
  http_status: number | null;
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
  cost_usd: number;
  latency_ms: number;
  price_version: string;
}

export interface EvalRow {
  evaluator: string;
  score: number;
  passed: boolean;
  details: Record<string, unknown>;
}

export interface Citation {
  index: number;
  chunk_id: string;
  doc_name: string;
  heading: string;
  relevance: number;
  snippet?: string;
}

export interface Claim {
  text: string;
  supported: boolean;
  semantic: number;
  lexical: number;
  unsupported_numbers: string[];
  unsupported_entities?: string[];
  passage: number;
}

export interface DecisionRow {
  id: string;
  created_at: string;
  kind: string;
  severity: "info" | "warning" | "critical";
  actor: string;
  summary: string;
  details: Record<string, unknown>;
}

export interface DocumentRow {
  id: string;
  name: string;
  source: string;
  version: number;
  chunk_count: number;
  token_count: number;
  quarantined_chunks: number;
  updated_at: string;
}

export interface ChunkRow {
  id: string;
  idx: number;
  heading: string;
  text: string;
  token_count: number;
  quarantined: boolean;
  injection_findings: string[];
}

export interface IngestReport {
  document_id: string;
  name: string;
  version: number;
  status: string;
  chunks_total: number;
  added: number;
  removed: number;
  unchanged: number;
  quarantined: number;
  cache_invalidated: number;
}
