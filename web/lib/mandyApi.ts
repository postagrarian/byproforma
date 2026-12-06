import { PALETTE } from './palette'

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'

async function mandyFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}/mandy${path}`, {
    cache: 'no-store',
    ...init,
  })
  if (!res.ok) {
    throw new Error(`Mandy API ${res.status}: ${res.statusText}`)
  }
  return res.json()
}

export interface MandySummary {
  backend: string
  total_institutions: number
  total_aum_usd: number
  enriched_count: number
  active_rfp_count: number
  total_events: number
  total_contacts?: number
  by_segment: Record<string, { count: number; total_aum_usd: number; enriched: number }>
  top_ocios: [string, number][]
  top_consultants: [string, number][]
}

export interface MandyManager {
  name: string
  raw_name?: string
  role: string
  service_desc?: string
  service_codes?: string[]
  fee_usd?: number | null
  direct_fee_usd?: number | null
  indirect_fee_usd?: number | null
  source?: string
}

export interface MandyCitation {
  field: string
  value?: string
  source?: string
  url?: string
  as_of?: string
  confidence?: number
}

export interface MandyHistoricalFiling {
  year: number
  aum_usd?: number | null
  return_pct?: number | null
  realized_yield_pct?: number | null
  net_inv_yield_pct?: number | null
  funded_ratio_pct?: number | null
  discount_rate_pct?: number | null
  spending_rate_pct?: number | null
  fee_usd?: number | null
  fee_bps?: number | null
  ocio?: string | null
  consultant?: string | null
  managers?: string[]
  source?: string | null
}

export interface MandyInsight {
  id: string
  category: string
  severity: 'high' | 'medium' | 'info' | string
  headline: string
  detail: string
  metric_value?: number | null
  peer_median?: number | null
  delta?: number | null
  years_analyzed?: string | null
  institution_id?: string
  institution_name?: string
  segment?: string
  sub_segment?: string | null
  state?: string | null
  aum_usd?: number | null
  opportunity_score?: number
  current_ocio?: string | null
  investment_consultant?: string | null
  years_of_history?: number
}

export interface MandyPeerBenchmark {
  segment: string
  peer_count: number
  fee_sample_n: number
  return_sample_n: number
  median_fee_bps?: number | null
  p75_fee_bps?: number | null
  fee_benchmark_source?: string
  median_return_pct?: number | null
  return_benchmark_source?: string
  median_funded_pct?: number | null
  median_net_inv_yield_pct?: number | null
  median_alts_pct?: number | null
  median_spending_pct?: number | null
}

export interface MandyInsightsResponse {
  total_insights: number
  counts_by_category: Record<string, number>
  peer_benchmarks: Record<string, MandyPeerBenchmark>
  items: MandyInsight[]
}

export const INSIGHT_CATEGORY_LABELS: Record<string, string> = {
  performance: 'Performance Lag',
  fees: 'High / Rising Fees',
  provider_churn: 'Provider Churn',
  tenure_stale: 'Stale Tenure',
  funding_inflection: 'Funding / Yield',
  allocation_gap: 'Allocation Gap',
}

export interface MandyProfile {
  institution_id?: string
  current_ocio?: string | null
  ocio_tenure_years?: number | null
  ocio_source?: string | null
  investment_consultant?: string | null
  consultant_tenure_years?: number | null
  consultant_source?: string | null
  custodian?: string | null
  incumbent_managers?: MandyManager[]
  asset_allocation?: Record<string, number>
  allocation_as_of?: string | null
  total_fees_usd?: number | null
  estimated_fee_bps?: number | null
  funded_ratio_pct?: number | null
  discount_rate_pct?: number | null
  eroa_pct?: number | null
  return_1yr_pct?: number | null
  return_5yr_pct?: number | null
  return_10yr_pct?: number | null
  spending_rate_pct?: number | null
  net_inv_yield_pct?: number | null
  active_rfp?: boolean
  dossier_summary?: string | null
  citations?: MandyCitation[]
  historical_filings?: MandyHistoricalFiling[]
  insights?: MandyInsight[]
  peer_benchmarks?: MandyPeerBenchmark
}

export interface MandyInstitution {
  id: string
  name: string
  normalized_name: string
  segment: string
  sub_segment?: string | null
  ein?: string | null
  cik?: string | null
  dol_plan_num?: string | null
  ppd_id?: string | null
  city?: string | null
  state?: string | null
  website?: string | null
  aum_usd?: number | null
  aum_as_of_year?: number | null
  opportunity_score: number
  score_breakdown?: { points: number; factor: string; detail: string }[]
  enrichment_status: string
  source_name?: string | null
  source_url?: string | null
  last_enriched_at?: string | null
  profile?: MandyProfile | null
}

export interface MandyEvent {
  id: string
  institution_id?: string | null
  institution_name?: string | null
  event_type: string
  headline: string
  snippet?: string | null
  source_publication?: string | null
  source_url?: string | null
  published_date?: string | null
  entities_mentioned?: string[]
  mandate_size_usd?: number | null
  confidence?: number
}

export interface MandyContact {
  id: string
  institution_id: string
  full_name: string
  title: string
  role_category?: string | null
  compensation_usd?: number | null
  email?: string | null
  linkedin_url?: string | null
  source_name?: string | null
  source_url?: string | null
  as_of_year?: number | null
}

export interface MandyDossier {
  institution: MandyInstitution
  profile: MandyProfile | null
  contacts: MandyContact[]
  events: MandyEvent[]
}

export interface MandyCompetitorClient {
  id: string
  name: string
  segment: string
  sub_segment?: string | null
  state?: string | null
  aum_usd: number
  role: string
  fee_usd?: number | null
  service_codes?: string[]
  opportunity_score: number
}

export interface MandyCompetitor {
  name: string
  roles: string[]
  mandate_count: number
  total_aum_usd: number
  total_fees_usd: number
  segments: Record<string, number>
  clients: MandyCompetitorClient[]
}

export interface MandyAgentRun {
  id: string
  agent_name: string
  stage: string
  status: string
  items_processed: number
  items_upserted: number
  error_message?: string | null
  started_at?: string | null
  finished_at?: string | null
}

export const SEGMENT_LABELS: Record<string, string> = {
  endowment_foundation: 'E&F / Hospitals',
  public_db: 'Public DB',
  private_db: 'Private DB',
  insurance: 'Insurance',
}

export const SEGMENT_COLORS: Record<string, string> = {
  endowment_foundation: PALETTE.ink,
  private_db: PALETTE.orange,
  public_db: PALETTE.blue,
  insurance: PALETTE.slate,
}

export const ALLOC_COLORS: Record<string, string> = {
  public_equity: PALETTE.ink,
  fixed_income: PALETTE.slate,
  private_equity: PALETTE.orange,
  private_equity_alts: PALETTE.orange,
  other_alternatives_990: PALETTE.orange,
  real_assets: PALETTE.brown,
  hedge_funds: PALETTE.blue,
  private_credit: '#555555',
  public_securities_990: PALETTE.ink,
  pooled_funds_master_trust: PALETTE.blue,
  cash_other: '#cccccc',
}

export function fmtUsd(v?: number | null): string {
  if (v == null || Number.isNaN(v)) return '—'
  if (v >= 1e12) return `$${(v / 1e12).toFixed(2)}T`
  if (v >= 1e9) return `$${(v / 1e9).toFixed(2)}B`
  if (v >= 1e6) return `$${(v / 1e6).toFixed(1)}M`
  if (v >= 1e3) return `$${(v / 1e3).toFixed(0)}K`
  return `$${v.toFixed(0)}`
}

export function fmtSubSegment(s?: string | null): string {
  if (!s) return '—'
  return s.replace(/_/g, ' ').replace(/\bdb\b/gi, 'DB').replace(/\bpc\b/gi, 'P&C')
}

export function getSummary() {
  return mandyFetch<MandySummary>('/summary')
}

export function getInstitutions(params: Record<string, string | number | boolean | undefined>) {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== '' && v !== null) {
      qs.set(k, String(v))
    }
  }
  return mandyFetch<{ total: number; limit: number; offset: number; items: MandyInstitution[] }>(
    `/institutions?${qs.toString()}`
  )
}

export function getInstitutionDossier(id: string) {
  return mandyFetch<MandyDossier>(`/institutions/${encodeURIComponent(id)}`)
}

export function getCompetitors(limit = 80) {
  return mandyFetch<MandyCompetitor[]>(`/competitors?limit=${limit}`)
}

export function getInsights(params: {
  category?: string
  severity?: string
  segment?: string
  limit?: number
} = {}) {
  const qs = new URLSearchParams()
  if (params.category) qs.set('category', params.category)
  if (params.severity) qs.set('severity', params.severity)
  if (params.segment) qs.set('segment', params.segment)
  qs.set('limit', String(params.limit ?? 150))
  return mandyFetch<MandyInsightsResponse>(`/insights?${qs.toString()}`)
}

export function getEvents(eventType?: string, limit = 80) {
  const qs = new URLSearchParams({ limit: String(limit) })
  if (eventType) qs.set('event_type', eventType)
  return mandyFetch<MandyEvent[]>(`/events?${qs.toString()}`)
}

export function getRuns(limit = 30) {
  return mandyFetch<MandyAgentRun[]>(`/runs?limit=${limit}`)
}

export function triggerScouts(segments?: string[]) {
  return mandyFetch<{ status: string }>('/run/scouts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ segments: segments && segments.length ? segments : null }),
  })
}

export function triggerEnrich(body: {
  institution_ids?: string[]
  segments?: string[]
  per_segment_limit?: number
}) {
  return mandyFetch<{ status: string }>('/run/enrich', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export function triggerMarketSweep() {
  return mandyFetch<{ status: string }>('/run/market-sweep', {
    method: 'POST',
  })
}
