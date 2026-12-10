export const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'

async function mandyFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const method = (init?.method || 'GET').toUpperCase()
  const maxAttempts = method === 'GET' ? 3 : 1
  let lastErr: unknown
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    try {
      const res = await fetch(`${API_BASE}/mandy${path}`, {
        cache: 'no-store',
        ...init,
      })
      if (res.ok) {
        return res.json()
      }
      if (attempt < maxAttempts - 1 && (res.status === 502 || res.status === 503 || res.status === 504)) {
        await new Promise((r) => setTimeout(r, 900 * (attempt + 1)))
        continue
      }
      throw new Error(`Mandy API ${res.status}: ${res.statusText}`)
    } catch (err) {
      lastErr = err
      const isNetworkErr = err instanceof TypeError
      if (attempt < maxAttempts - 1 && isNetworkErr) {
        await new Promise((r) => setTimeout(r, 900 * (attempt + 1)))
        continue
      }
      throw err
    }
  }
  throw lastErr instanceof Error ? lastErr : new Error('Failed to fetch Mandy API')
}

export interface MandySummary {
  backend: string
  total_institutions: number
  total_aum_usd: number
  enriched_count: number
  active_rfp_count: number
  total_events: number
  total_contacts?: number
  unique_entity_bundles?: number
  multi_entity_groups?: number
  by_segment: Record<string, { count: number; total_aum_usd: number; enriched: number }>
  top_ocios: [string, number][]
  top_consultants: [string, number][]
}

export interface MandyFidelityFactor {
  factor: string
  points: number
  max_points: number
  detail: string
}

export interface MandyFidelity {
  score: number
  grade: 'High' | 'Moderate' | 'Low' | string
  summary: string
  factors: MandyFidelityFactor[]
}

export interface MandyBundleInfo {
  bundle_key: string
  bundle_label: string
  bundle_count: number
  bundle_aum_usd: number
  bundle_segments: string[]
  member_ids: string[]
}

export interface MandyRelatedEntity {
  id: string
  name: string
  segment: string
  sub_segment?: string | null
  state?: string | null
  aum_usd?: number | null
  aum_as_of_year?: number | null
  opportunity_score: number
  enrichment_status: string
  ein?: string | null
  cik?: string | null
  dol_plan_num?: string | null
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
  fidelity?: MandyFidelity | null
  bundle?: MandyBundleInfo | null
  bundle_children?: MandyRelatedEntity[]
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
  fidelity?: MandyFidelity | null
  bundle?: MandyBundleInfo | null
  related_entities?: MandyRelatedEntity[]
}

export interface MandyCompetitorClient {
  id: string
  name: string
  segment: string
  sub_segment?: string | null
  state?: string | null
  aum_usd: number
  aum_tier?: string
  role: string
  fee_usd?: number | null
  provider_fee_bps?: number | null
  client_fee_bps?: number | null
  effective_fee_bps?: number | null
  aum_growth_1yr_pct?: number | null
  aum_cagr_pct?: number | null
  return_1yr_pct?: number | null
  return_5yr_pct?: number | null
  net_inv_yield_pct?: number | null
  service_codes?: string[]
  opportunity_score: number
}

export interface MandyWinLossEvent {
  outcome: 'win' | 'loss'
  service_type: 'ocio' | 'consultant' | 'manager' | string
  date: string
  institution_id?: string | null
  institution_name?: string | null
  counterparty?: string | null
  source: 'filing' | 'press' | string
  headline?: string | null
}

export interface MandyFeeBucket {
  avg_fee_bps?: number | null
  fee_sample_n: number
  mandate_count: number
  total_fees_usd: number
}

export interface MandyCompetitor {
  name: string
  is_jpmorgan?: boolean
  roles: string[]
  mandate_count: number
  total_aum_usd: number
  total_fees_usd: number
  segments: Record<string, number>
  wins_by_role?: Record<string, number>
  losses_by_role?: Record<string, number>
  total_wins?: number
  total_losses?: number
  net_wins?: number
  win_loss_events?: MandyWinLossEvent[]
  avg_aum_growth_1yr_pct?: number | null
  avg_aum_cagr_pct?: number | null
  aum_growth_sample_n?: number
  avg_return_1yr_pct?: number | null
  avg_return_5yr_pct?: number | null
  avg_net_inv_yield_pct?: number | null
  performance_sample_n?: number
  avg_fee_bps?: number | null
  fee_sample_n?: number
  fees_by_segment?: Record<string, MandyFeeBucket>
  fees_by_aum_tier?: Record<string, MandyFeeBucket>
  clients: MandyCompetitorClient[]
}

export const AUM_TIER_LABELS: Record<string, string> = {
  lt_250m: '<$250M',
  '250_500': '$250M–$500M',
  '500_1000': '$500M–$1B',
  '1000_2500': '$1B–$2.5B',
  '2500_5000': '$2.5B–$5B',
  gt_5b: '>$5B',
}

export function isJpmorganFirm(comp?: { name: string; is_jpmorgan?: boolean } | null): boolean {
  if (!comp) return false
  if (typeof comp.is_jpmorgan === 'boolean') return comp.is_jpmorgan
  return /\bj\.?\s*p\.?\s*morgan\b|\bjpmorgan\b/i.test(comp.name)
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
  endowment_foundation: '#2563EB',
  private_db: '#0F172A',
  public_db: '#0D9488',
  insurance: '#D97706',
}

export const ALLOC_COLORS: Record<string, string> = {
  public_equity: '#1D4ED8',
  fixed_income: '#475569',
  private_equity: '#D97706',
  private_equity_alts: '#D97706',
  other_alternatives_990: '#EA580C',
  real_assets: '#0D9488',
  hedge_funds: '#6366F1',
  private_credit: '#7C3AED',
  public_securities_990: '#1D4ED8',
  pooled_funds_master_trust: '#0284C7',
  cash_other: '#CBD5E1',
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

export function fmtDuration(start?: string | null, end?: string | null): string {
  if (!start || !end) return '—'
  const s = Date.parse(start)
  const e = Date.parse(end)
  if (Number.isNaN(s) || Number.isNaN(e) || e < s) return '—'
  const secs = Math.round((e - s) / 1000)
  if (secs < 60) return `${secs}s`
  const mins = Math.floor(secs / 60)
  const rem = secs % 60
  return `${mins}m ${rem}s`
}

export function getSummary() {
  return mandyFetch<MandySummary>('/summary')
}

export function buildInstitutionQuery(params: Record<string, string | number | boolean | undefined>) {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== '' && v !== null) {
      qs.set(k, String(v))
    }
  }
  return qs.toString()
}

export function getInstitutions(params: Record<string, string | number | boolean | undefined>) {
  const query = buildInstitutionQuery(params)
  return mandyFetch<{ total: number; limit: number; offset: number; items: MandyInstitution[] }>(
    `/institutions?${query}`
  )
}

export function getExportCsvUrl(params: Record<string, string | number | boolean | undefined>) {
  const query = buildInstitutionQuery(params)
  return `${API_BASE}/mandy/export?${query}`
}

export function getInstitutionDossier(id: string) {
  return mandyFetch<MandyDossier>(`/institutions/${encodeURIComponent(id)}`)
}

export function getCompetitors(limit = 80) {
  return mandyFetch<MandyCompetitor[]>(`/competitors?limit=${limit}`)
}

export interface MandyReportPdf {
  institution_id: string
  institution_name: string
  segment: string
  sub_segment?: string | null
  state?: string | null
  aum_usd?: number | null
  current_ocio?: string | null
  investment_consultant?: string | null
  title: string
  url: string
  source: string
  parsed_intel: boolean
  report_year?: number | null
  report_date?: string | null
  discovered_at?: string | null
}

export interface MandyReportPdfsResponse {
  total: number
  parsed_count: number
  institution_count: number
  items: MandyReportPdf[]
}

export function getReportPdfs(
  params: {
    segment?: string
    q?: string
    parsed_only?: boolean
    limit?: number
  } = {}
) {
  const qs = new URLSearchParams()
  if (params.segment) qs.set('segment', params.segment)
  if (params.q) qs.set('q', params.q)
  if (params.parsed_only) qs.set('parsed_only', 'true')
  qs.set('limit', String(params.limit ?? 250))
  return mandyFetch<MandyReportPdfsResponse>(`/reports?${qs.toString()}`)
}

export function getInsights(
  params: {
    category?: string
    severity?: string
    segment?: string
    limit?: number
  } = {}
) {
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

export function getActiveJobs() {
  return mandyFetch<{ active_jobs: string[] }>('/jobs')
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

export function triggerDeepDive(
  institutionId: string,
  body: {
    website_url?: string
    custom_query?: string
    include_related?: boolean
    download_990_xml?: boolean
    load_dol_sch_c?: boolean
    run_web_intel?: boolean
    scrape_websites?: boolean
    parse_10k_footnotes?: boolean
  } = {}
) {
  return mandyFetch<{ status: string; stage: string; institution_id: string }>(
    `/institutions/${encodeURIComponent(institutionId)}/deep-dive`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }
  )
}
