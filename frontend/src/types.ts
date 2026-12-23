// 与后端 FastAPI 的数据契约。字段名与后端 JSON 一一对应；
// 可空字段显式标注 `| null` / `?`，避免前端到处手写空值防御。

export type GateResult = 'unknown' | 'pass' | 'fail'
export type Verdict = 'strong_yes' | 'weak_yes' | 'no'
export type SignalLevel = 'rising' | 'neutral' | 'declining'
export type FeedbackSignal = 'up' | 'down' | 'star'

export interface MarketSignal {
  level: SignalLevel
  source: string
  updated_at: string
}

export interface Repo {
  full_name: string
  lang: string | null
  lang_bucket: string | null
  description: string | null
  stars: number | null
  forks: number | null
  trend_score: number | null
  gate_result: GateResult | null
}

export interface Overview {
  repos: Repo[]
  total_repos: number
  daily_dates: string[]
  weekly_weeks: string[]
  market_signals: Record<string, MarketSignal>
}

// ---- daily ----

export interface NewFace {
  full_name: string
  description: string | null
  lang: string | null
  stars: number | null
  forks: number | null
  trend_score: number | null
  gate_result: GateResult | null
  is_proxy: boolean
  reason: string
  verdict: string
}

export interface FamiliarItem {
  full_name: string
  description: string | null
  lang: string | null
  stars: number | null
  forks: number | null
  trend_score: number | null
  gate_result: GateResult | null
  is_proxy: boolean
  llm_status?: string
  llm_verdict?: Verdict | null
  quality_score?: number | null
  profile_boost?: number
  reason: string
  evidence?: unknown[]
  unverified_flags?: string[]
  scores?: Record<string, number> | null
  tech_stack?: string[]
  cache_key?: string
}

export interface ExploreItem {
  full_name: string
  description: string | null
  lang: string | null
  stars: number | null
  forks: number | null
  trend_score: number | null
  gate_result: GateResult | null
  is_proxy: boolean | null
  cycle: number
  draw_count: number
  source?: string
  reason: string
  verdict: string
  profile_boost?: number
}

export interface WatchlistChange {
  full_name: string
  detail?: string
}

export interface WatchlistChanges {
  added: WatchlistChange[]
  removed: WatchlistChange[]
  changed: WatchlistChange[]
}

export interface DailyColumns {
  new_faces: NewFace[]
  familiar: FamiliarItem[]
  explore: ExploreItem[]
  watchlist_changes: WatchlistChanges
}

export interface DailyStats {
  unknown: number
  pass: number
  fail: number
  selected: { new_faces: number; familiar: number; explore: number }
}

export interface DailyReport {
  date: string
  llm_status: string
  quotas: { new_faces: number; familiar: number; explore: number }
  stats: DailyStats
  columns: DailyColumns
  insight?: string | null
  replayed?: boolean
}

// ---- weekly ----

export interface Momentum {
  value: number | null
  pct: number | null
  source: 'snapshot' | 'proxy' | string
  from?: number
  to?: number
  prev_date?: string
  proxy_trend_score?: number
  note?: string
}

export interface WeeklyTopItem {
  rank: number
  full_name: string
  description: string | null
  lang: string | null
  lang_bucket: string | null
  gate_result: GateResult | null
  trend_score: number | null
  is_proxy: boolean
  score_date: string
  stars: number | null
  topics: string[]
  momentum: Momentum
  picks: unknown[]
}

export interface WeeklyReport {
  week: string
  start: string
  end: string
  llm_status: string
  stats: { repos: number; top10: number; picks: number }
  top10: WeeklyTopItem[]
  replayed?: boolean
}

// ---- profile ----

export interface Profile {
  present: boolean
  preferred_langs?: string[]
  preferred_lang_buckets?: string[]
  explore_budget?: number
  label_count?: number
  source?: string
}

export interface FeedbackPayload {
  full_name: string
  signal: FeedbackSignal
  date?: string
  dwell_ms?: number
  source?: string
}

// ---- 前端本地领域类型 ----

export type DashboardErrorKind = 'network' | 'http' | 'json' | 'unknown'

export interface DashboardError {
  kind: DashboardErrorKind
  status?: number
  message: string
  context?: string
}

// ---- 扫描后台任务 ----

export interface ScanJob {
  job_id: string
  status: 'running' | 'done' | 'error'
  phase?: string
  progress?: number
  started_at: string
  finished_at?: string | null
  result?: {
    rc: number
    mode: 'real' | 'offline'
    note: string
    db_path: string
    daily_dates: string[]
    weekly_weeks: string[]
  } | null
  error?: string | null
}
