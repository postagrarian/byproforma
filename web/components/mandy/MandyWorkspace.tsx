'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  API_BASE,
  MandyAgentRun,
  MandyCompetitor,
  MandyEvent,
  MandyInsightsResponse,
  MandyInstitution,
  MandyReportPdfsResponse,
  MandySummary,
  getActiveJobs,
  getCompetitors,
  getEvents,
  getInsights,
  getInstitutions,
  getReportPdfs,
  getRuns,
  getSummary,
  triggerEnrich,
} from '@/lib/mandyApi'
import CompetitorsTab from './CompetitorsTab'
import DossierDrawer from './DossierDrawer'
import InsightsTab from './InsightsTab'
import ProspectsTab, { ProspectSortBy } from './ProspectsTab'
import ReportsTab from './ReportsTab'
import SignalsTab from './SignalsTab'

type Tab = 'prospects' | 'insights' | 'competitors' | 'reports' | 'signals'

function parseAumBand(band: string): { min_aum?: number; max_aum?: number } {
  if (band === '250_500') return { min_aum: 250_000_000, max_aum: 500_000_000 }
  if (band === '500_1000') return { min_aum: 500_000_000, max_aum: 1_000_000_000 }
  if (band === '1000_2500') return { min_aum: 1_000_000_000, max_aum: 2_500_000_000 }
  if (band === '2500_5000') return { min_aum: 2_500_000_000, max_aum: 5_000_000_000 }
  return {}
}

export default function MandyWorkspace() {
  const [tab, setTab] = useState<Tab>('prospects')
  const [summary, setSummary] = useState<MandySummary | null>(null)
  const [institutions, setInstitutions] = useState<MandyInstitution[]>([])
  const [totalInst, setTotalInst] = useState(0)
  const [competitors, setCompetitors] = useState<MandyCompetitor[]>([])
  const [selectedComp, setSelectedComp] = useState<string | null>(null)
  const [events, setEvents] = useState<MandyEvent[]>([])
  const [runs, setRuns] = useState<MandyAgentRun[]>([])
  const [activeJobs, setActiveJobs] = useState<string[]>([])
  const [insightsData, setInsightsData] = useState<MandyInsightsResponse | null>(null)
  const [insightCategory, setInsightCategory] = useState('')
  const [insightSeverity, setInsightSeverity] = useState('')
  const [insightSegment, setInsightSegment] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)

  // Screener Filters
  const [segment, setSegment] = useState('')
  const [stateFilter, setStateFilter] = useState('')
  const [searchQ, setSearchQ] = useState('')
  const [debouncedQ, setDebouncedQ] = useState('')
  const [enrichmentStatus, setEnrichmentStatus] = useState('')
  const [aumBand, setAumBand] = useState('')
  const [rfpOnly, setRfpOnly] = useState(false)
  const [bundleRelated, setBundleRelated] = useState(true)
  const [sortBy, setSortBy] = useState<ProspectSortBy>('score_desc')
  const [offset, setOffset] = useState(0)
  const limit = 40

  // Competitors filter
  const [compSearch, setCompSearch] = useState('')
  const [compRole, setCompRole] = useState('')

  // Signals filter
  const [eventTypeFilter, setEventTypeFilter] = useState('')

  // Reports filter
  const [reportsData, setReportsData] = useState<MandyReportPdfsResponse | null>(null)
  const [reportSegment, setReportSegment] = useState('')
  const [reportSearch, setReportSearch] = useState('')
  const [debouncedReportQ, setDebouncedReportQ] = useState('')
  const [reportParsedOnly, setReportParsedOnly] = useState(false)

  // Agent controls
  const [enrichLimit, setEnrichLimit] = useState(10)
  const [enrichSegment, setEnrichSegment] = useState('')
  const [actionBanner, setActionBanner] = useState<string | null>(null)
  const [loadingList, setLoadingList] = useState(false)
  const [apiError, setApiError] = useState<string | null>(null)

  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedQ(searchQ.trim())
      setOffset(0)
    }, 250)
    return () => window.clearTimeout(t)
  }, [searchQ])

  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedReportQ(reportSearch.trim())
    }, 250)
    return () => window.clearTimeout(t)
  }, [reportSearch])

  const loadSummaryAndRuns = useCallback(async () => {
    try {
      const [s, r, j] = await Promise.all([getSummary(), getRuns(25), getActiveJobs()])
      setSummary(s)
      setRuns(r)
      setActiveJobs(j.active_jobs || [])
      setApiError(null)
    } catch (e) {
      setApiError(e instanceof Error ? e.message : 'Unable to reach Mandy API')
    }
  }, [])

  const aumBounds = useMemo(() => parseAumBand(aumBand), [aumBand])

  const prospectQueryParams = useMemo(
    () => ({
      segment: segment || undefined,
      state: stateFilter.trim().toUpperCase() || undefined,
      min_aum: aumBounds.min_aum,
      max_aum: aumBounds.max_aum,
      enrichment_status: enrichmentStatus || undefined,
      has_rfp: rfpOnly ? true : undefined,
      q: debouncedQ || undefined,
      bundle_related: bundleRelated,
      sort_by: sortBy,
    }),
    [segment, stateFilter, aumBounds, enrichmentStatus, rfpOnly, debouncedQ, bundleRelated, sortBy]
  )

  const loadProspects = useCallback(async () => {
    setLoadingList(true)
    try {
      const res = await getInstitutions({
        ...prospectQueryParams,
        limit,
        offset,
      })
      setInstitutions(res.items)
      setTotalInst(res.total)
      setApiError(null)
    } catch (e) {
      setApiError(e instanceof Error ? e.message : 'Unable to load prospects')
    } finally {
      setLoadingList(false)
    }
  }, [prospectQueryParams, offset])

  const loadCompetitors = useCallback(async () => {
    try {
      const list = await getCompetitors(100)
      setCompetitors(list)
      if (!selectedComp && list.length > 0) {
        setSelectedComp(list[0].name)
      }
    } catch {
      // handled by summary banner
    }
  }, [selectedComp])

  const loadEvents = useCallback(async () => {
    try {
      const ev = await getEvents(eventTypeFilter || undefined, 100)
      setEvents(ev)
    } catch {
      // handled by summary banner
    }
  }, [eventTypeFilter])

  const loadInsights = useCallback(async () => {
    try {
      const res = await getInsights({
        category: insightCategory || undefined,
        severity: insightSeverity || undefined,
        segment: insightSegment || undefined,
        limit: 150,
      })
      setInsightsData(res)
    } catch {
      // handled by summary banner
    }
  }, [insightCategory, insightSeverity, insightSegment])

  const loadReports = useCallback(async () => {
    try {
      const res = await getReportPdfs({
        segment: reportSegment || undefined,
        q: debouncedReportQ || undefined,
        parsed_only: reportParsedOnly,
        limit: 250,
      })
      setReportsData(res)
    } catch {
      // handled by summary banner
    }
  }, [reportSegment, debouncedReportQ, reportParsedOnly])

  useEffect(() => {
    loadSummaryAndRuns()
    loadInsights()
  }, [loadSummaryAndRuns, loadInsights])

  useEffect(() => {
    if (tab === 'prospects') loadProspects()
  }, [tab, loadProspects])

  useEffect(() => {
    if (tab === 'insights') loadInsights()
  }, [tab, loadInsights])

  useEffect(() => {
    if (tab === 'competitors') loadCompetitors()
  }, [tab, loadCompetitors])

  useEffect(() => {
    if (tab === 'signals') loadEvents()
  }, [tab, loadEvents])

  useEffect(() => {
    if (tab === 'reports') loadReports()
  }, [tab, loadReports])

  // Trust ONLY the live in-process job registry here: run-history rows can be
  // frozen at status='running' by a deploy restart, which previously kept this
  // poll (and the table refetch) spinning forever.
  const isRunning = activeJobs.length > 0

  useEffect(() => {
    if (!isRunning) return
    const id = window.setInterval(() => {
      loadSummaryAndRuns()
      if (tab === 'prospects') loadProspects()
    }, 6000)
    return () => window.clearInterval(id)
  }, [isRunning, loadSummaryAndRuns, loadProspects, tab])

  const runAction = async (label: string, fn: () => Promise<unknown>) => {
    setActionBanner(`Dispatching ${label}...`)
    try {
      const res = (await fn()) as { status?: string }
      if (res?.status === 'already_running') {
        setActionBanner(`${label} is already running in the background.`)
      } else {
        setActionBanner(`${label} queued — live status polling enabled.`)
      }
      window.setTimeout(loadSummaryAndRuns, 1200)
    } catch (e) {
      setActionBanner(`Error: ${e instanceof Error ? e.message : 'Failed to start job'}`)
    }
  }

  const refreshActiveTab = () => {
    loadSummaryAndRuns()
    if (tab === 'prospects') loadProspects()
    if (tab === 'insights') loadInsights()
    if (tab === 'competitors') loadCompetitors()
    if (tab === 'reports') loadReports()
    if (tab === 'signals') loadEvents()
  }

  const coveragePct =
    summary && summary.total_institutions > 0
      ? Math.round((summary.enriched_count / summary.total_institutions) * 100)
      : 0

  return (
    <div className="min-h-dvh bg-slate-50 text-slate-900 font-normal flex flex-col">
      {/* Institutional Dark Topbar */}
      <header className="bg-slate-950 text-white border-b border-slate-800 px-4 sm:px-6 h-14 flex items-center justify-between gap-4 shrink-0">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-7 h-7 rounded bg-emerald-500 text-slate-950 font-bold text-sm flex items-center justify-center shrink-0">
            M
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="font-semibold text-sm tracking-tight text-white">MANDY</span>
              <span className="text-[10px] font-medium uppercase tracking-wider bg-slate-800 text-slate-300 px-1.5 py-0.5 rounded">
                OCIO Intelligence
              </span>
            </div>
            <div className="text-[11px] text-slate-400 hidden sm:block truncate">
              US Institutional Universe ($250M–$5B) · E&amp;F · Public DB · Private DB · Insurance
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2.5">
          {isRunning ? (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/15 border border-emerald-500/40 px-2.5 py-1 text-[11px] font-medium text-emerald-300">
              <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
              Pipeline Active
            </span>
          ) : (
            <span className="hidden md:inline-flex items-center gap-1.5 rounded-full bg-slate-900 border border-slate-800 px-2.5 py-1 text-[11px] text-slate-400">
              <span className="w-1.5 h-1.5 rounded-full bg-slate-500" />
              Store: {summary?.backend || 'connecting'}
            </span>
          )}
          <button
            type="button"
            onClick={refreshActiveTab}
            className="px-3 py-1.5 rounded-md border border-slate-700 bg-slate-900 hover:bg-slate-800 text-xs font-medium text-slate-200 cursor-pointer"
          >
            Refresh
          </button>
        </div>
      </header>

      <div className="flex-1 flex flex-col lg:flex-row min-h-0">
        {/* Institutional Navigation Rail */}
        <aside className="lg:w-60 lg:shrink-0 bg-white border-b lg:border-b-0 lg:border-r border-slate-200 flex flex-col justify-between">
          <div className="p-3">
            <div className="hidden lg:block px-2.5 pb-2 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              Workspaces
            </div>
            <nav className="flex lg:flex-col gap-1 overflow-x-auto lg:overflow-visible">
              {(
                [
                  { id: 'prospects', label: 'Prospects Screener', count: summary?.total_institutions },
                  { id: 'insights', label: 'Peer Insights', count: insightsData?.total_insights },
                  { id: 'competitors', label: 'Competitor Matrix', count: competitors.length || undefined },
                  { id: 'reports', label: 'Investment Reports', count: reportsData?.total },
                  { id: 'signals', label: 'Signals & Pipeline', count: summary?.total_events },
                ] as const
              ).map((item) => {
                const active = tab === item.id
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setTab(item.id)}
                    className={`px-3 py-2 rounded-md text-left text-xs flex items-center justify-between gap-2 whitespace-nowrap cursor-pointer transition-colors ${
                      active
                        ? 'bg-slate-900 text-white font-semibold'
                        : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900 font-medium'
                    }`}
                  >
                    <span>{item.label}</span>
                    {item.count !== undefined && (
                      <span
                        className={`text-[10px] tabular-nums px-1.5 py-0.5 rounded ${
                          active ? 'bg-slate-800 text-slate-200' : 'bg-slate-100 text-slate-500'
                        }`}
                      >
                        {item.count.toLocaleString()}
                      </span>
                    )}
                  </button>
                )
              })}
            </nav>

            {/* Coverage Card */}
            {summary && (
              <div className="hidden lg:block mt-5 p-3 rounded-lg bg-slate-50 border border-slate-200 space-y-2">
                <div className="flex items-center justify-between text-[11px]">
                  <span className="font-semibold text-slate-700">Enrichment Coverage</span>
                  <span className="tabular-nums font-semibold text-slate-900">{coveragePct}%</span>
                </div>
                <div className="h-1.5 w-full rounded-full bg-slate-200 overflow-hidden">
                  <div
                    className="h-full bg-emerald-500 rounded-full transition-all"
                    style={{ width: `${coveragePct}%` }}
                  />
                </div>
                <div className="text-[11px] text-slate-500 tabular-nums">
                  {summary.enriched_count.toLocaleString()} / {summary.total_institutions.toLocaleString()} institutions
                </div>
              </div>
            )}
          </div>

          <div className="hidden lg:block px-4 py-3 border-t border-slate-200 text-[11px] text-slate-500">
            <div className="font-semibold text-slate-800">byProforma Research</div>
            <div>IRS 990 · DOL 5500 · PPD · SEC 10-K</div>
          </div>
        </aside>

        {/* Main Workspace Canvas */}
        <main className="flex-1 min-w-0 p-4 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
            <div>
              <h1 className="text-base font-semibold text-slate-900 mb-0!">
                {tab === 'prospects' && 'Institutional Prospect Screener'}
                {tab === 'insights' && 'Multi-Year Competitive Insights & Peer Benchmarks'}
                {tab === 'competitors' && 'Service Provider & Competitor Landscape'}
                {tab === 'reports' && 'Investment Report PDFs (Sorted by Recency)'}
                {tab === 'signals' && 'Market Signals & Multi-Agent Pipeline'}
              </h1>
            </div>
          </div>

          {apiError && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 mb-4 text-xs font-medium text-rose-800 flex items-center justify-between gap-3">
              <span>
                API Error: {apiError} — backend (<code className="font-mono">{API_BASE}</code>) may be redeploying or temporarily unreachable.
              </span>
              <button
                type="button"
                onClick={refreshActiveTab}
                className="px-2.5 py-1 rounded bg-rose-700 hover:bg-rose-800 text-white text-[11px] font-semibold shrink-0 cursor-pointer"
              >
                Retry
              </button>
            </div>
          )}

          {actionBanner && (
            <div className="rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 mb-4 text-xs flex items-center justify-between shadow-2xs">
              <span className="font-medium text-slate-800">{actionBanner}</span>
              <button
                type="button"
                onClick={() => setActionBanner(null)}
                className="text-[11px] font-semibold text-slate-500 hover:text-slate-900 cursor-pointer"
              >
                Dismiss
              </button>
            </div>
          )}

          {tab === 'prospects' && (
            <ProspectsTab
              summary={summary}
              institutions={institutions}
              totalInst={totalInst}
              loadingList={loadingList}
              limit={limit}
              offset={offset}
              setOffset={setOffset}
              segment={segment}
              setSegment={setSegment}
              stateFilter={stateFilter}
              setStateFilter={setStateFilter}
              searchQ={searchQ}
              setSearchQ={setSearchQ}
              enrichmentStatus={enrichmentStatus}
              setEnrichmentStatus={setEnrichmentStatus}
              aumBand={aumBand}
              setAumBand={setAumBand}
              rfpOnly={rfpOnly}
              setRfpOnly={setRfpOnly}
              bundleRelated={bundleRelated}
              setBundleRelated={setBundleRelated}
              sortBy={sortBy}
              setSortBy={setSortBy}
              onSelectInstitution={(id) => setSelectedId(id)}
              onEnrichSelected={(ids) =>
                runAction(`Deep Enrichment (${ids.length} selected)`, () =>
                  triggerEnrich({ institution_ids: ids })
                )
              }
              exportParams={prospectQueryParams}
            />
          )}

          {tab === 'insights' && (
            <InsightsTab
              insightsData={insightsData}
              insightCategory={insightCategory}
              setInsightCategory={setInsightCategory}
              insightSeverity={insightSeverity}
              setInsightSeverity={setInsightSeverity}
              insightSegment={insightSegment}
              setInsightSegment={setInsightSegment}
              onSelectInstitution={(id) => setSelectedId(id)}
            />
          )}

          {tab === 'competitors' && (
            <CompetitorsTab
              competitors={competitors}
              selectedComp={selectedComp}
              setSelectedComp={setSelectedComp}
              compSearch={compSearch}
              setCompSearch={setCompSearch}
              compRole={compRole}
              setCompRole={setCompRole}
              onSelectInstitution={(id) => setSelectedId(id)}
            />
          )}

          {tab === 'reports' && (
            <ReportsTab
              reportsData={reportsData}
              reportSegment={reportSegment}
              setReportSegment={setReportSegment}
              reportSearch={reportSearch}
              setReportSearch={setReportSearch}
              parsedOnly={reportParsedOnly}
              setParsedOnly={setReportParsedOnly}
              onSelectInstitution={(id) => setSelectedId(id)}
            />
          )}

          {tab === 'signals' && (
            <SignalsTab
              events={events}
              runs={runs}
              activeJobs={activeJobs}
              eventTypeFilter={eventTypeFilter}
              setEventTypeFilter={setEventTypeFilter}
              enrichSegment={enrichSegment}
              setEnrichSegment={setEnrichSegment}
              enrichLimit={enrichLimit}
              setEnrichLimit={setEnrichLimit}
              runAction={runAction}
              onSelectInstitution={(id) => setSelectedId(id)}
            />
          )}
        </main>
      </div>

      {/* Institutional Dossier Slide-Over */}
      <DossierDrawer
        institutionId={selectedId}
        onClose={() => setSelectedId(null)}
        onSelectInstitution={(id) => setSelectedId(id)}
        onEnrichTriggered={refreshActiveTab}
      />
    </div>
  )
}
