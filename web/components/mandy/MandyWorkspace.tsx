'use client'

import Image from 'next/image'
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  ALLOC_COLORS,
  INSIGHT_CATEGORY_LABELS,
  MandyAgentRun,
  MandyCompetitor,
  MandyEvent,
  MandyInsightsResponse,
  MandyInstitution,
  MandySummary,
  SEGMENT_COLORS,
  SEGMENT_LABELS,
  fmtSubSegment,
  fmtUsd,
  getCompetitors,
  getEvents,
  getInsights,
  getInstitutions,
  getRuns,
  getSummary,
  triggerEnrich,
  triggerMarketSweep,
  triggerScouts,
} from '@/lib/mandyApi'
import { PALETTE } from '@/lib/palette'
import AgentOscillator from './AgentOscillator'
import DossierDrawer from './DossierDrawer'

type Tab = 'prospects' | 'insights' | 'competitors' | 'signals'

const SEGMENTS = [
  { key: '', label: 'All Segments' },
  { key: 'endowment_foundation', label: 'E&F / Hospitals' },
  { key: 'private_db', label: 'Private DB' },
  { key: 'public_db', label: 'Public DB' },
  { key: 'insurance', label: 'Insurance' },
]

export default function MandyWorkspace() {
  const [tab, setTab] = useState<Tab>('prospects')
  const [summary, setSummary] = useState<MandySummary | null>(null)
  const [institutions, setInstitutions] = useState<MandyInstitution[]>([])
  const [totalInst, setTotalInst] = useState(0)
  const [competitors, setCompetitors] = useState<MandyCompetitor[]>([])
  const [selectedComp, setSelectedComp] = useState<string | null>(null)
  const [events, setEvents] = useState<MandyEvent[]>([])
  const [runs, setRuns] = useState<MandyAgentRun[]>([])
  const [insightsData, setInsightsData] = useState<MandyInsightsResponse | null>(null)
  const [insightCategory, setInsightCategory] = useState('')
  const [insightSeverity, setInsightSeverity] = useState('')
  const [insightSegment, setInsightSegment] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)

  // Filters
  const [segment, setSegment] = useState('')
  const [stateFilter, setStateFilter] = useState('')
  const [searchQ, setSearchQ] = useState('')
  const [debouncedQ, setDebouncedQ] = useState('')
  const [enrichedOnly, setEnrichedOnly] = useState(false)
  const [rfpOnly, setRfpOnly] = useState(false)
  const [sortBy, setSortBy] = useState<'aum_desc' | 'score_desc' | 'name_asc'>('score_desc')
  const [offset, setOffset] = useState(0)
  const limit = 40

  // Competitors filter
  const [compSearch, setCompSearch] = useState('')
  const [compRole, setCompRole] = useState('')

  // Signals filter
  const [eventTypeFilter, setEventTypeFilter] = useState('')

  // Agent controls
  const [enrichLimit, setEnrichLimit] = useState(10)
  const [enrichSegment, setEnrichSegment] = useState('')
  const [actionBanner, setActionBanner] = useState<string | null>(null)
  const [loadingList, setLoadingList] = useState(false)
  const [apiError, setApiError] = useState<string | null>(null)

  // Debounce search input
  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedQ(searchQ.trim())
      setOffset(0)
    }, 250)
    return () => window.clearTimeout(t)
  }, [searchQ])

  const loadSummaryAndRuns = useCallback(async () => {
    try {
      const [s, r] = await Promise.all([getSummary(), getRuns(25)])
      setSummary(s)
      setRuns(r)
      setApiError(null)
    } catch (e) {
      setApiError(e instanceof Error ? e.message : 'Unable to reach Mandy API')
    }
  }, [])

  const loadProspects = useCallback(async () => {
    setLoadingList(true)
    try {
      const res = await getInstitutions({
        segment: segment || undefined,
        state: stateFilter.trim().toUpperCase() || undefined,
        enrichment_status: enrichedOnly ? 'enriched' : undefined,
        has_rfp: rfpOnly ? true : undefined,
        q: debouncedQ || undefined,
        sort_by: sortBy,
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
  }, [segment, stateFilter, enrichedOnly, rfpOnly, debouncedQ, sortBy, offset])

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

  // Poll runs every 8s while any run is active
  const activeJobCount = useMemo(
    () => runs.filter((r) => r.status === 'running').length,
    [runs]
  )

  useEffect(() => {
    if (activeJobCount === 0) return
    const id = window.setInterval(() => {
      loadSummaryAndRuns()
      if (tab === 'prospects') loadProspects()
    }, 8000)
    return () => window.clearInterval(id)
  }, [activeJobCount, loadSummaryAndRuns, loadProspects, tab])

  const filteredCompetitors = useMemo(() => {
    return competitors.filter((c) => {
      if (compSearch && !c.name.toLowerCase().includes(compSearch.toLowerCase())) return false
      if (compRole && !c.roles.includes(compRole)) return false
      return true
    })
  }, [competitors, compSearch, compRole])

  const activeCompetitor = useMemo(
    () => filteredCompetitors.find((c) => c.name === selectedComp) || filteredCompetitors[0] || null,
    [filteredCompetitors, selectedComp]
  )

  const runAction = async (label: string, fn: () => Promise<unknown>) => {
    setActionBanner(`Dispatching ${label}...`)
    try {
      await fn()
      setActionBanner(`${label} queued in background — telemetry oscillator tracking active run.`)
      window.setTimeout(loadSummaryAndRuns, 1500)
    } catch (e) {
      setActionBanner(`Error: ${e instanceof Error ? e.message : 'Failed to start job'}`)
    }
  }

  return (
    <div className="min-h-dvh bg-white text-black flex flex-col">
      {/* Full-Width Editorial Masthead — gives the Mandy logo generous breathing room */}
      <header className="border-b border-black bg-white px-4 sm:px-6 py-4 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-5 min-w-0">
          <Image
            src="/mandy-logo.png"
            alt="Mandy — OCIO Competitive Research"
            width={300}
            height={97}
            unoptimized
            priority
            className="w-[235px] sm:w-[295px] h-auto block shrink-0"
          />
          <div className="hidden md:block border-l border-black/20 pl-5 leading-snug">
            <div className="text-[10px] font-bold uppercase tracking-[0.14em] text-black">
              Multi-Asset OCIO Intelligence
            </div>
            <div className="text-xs font-light text-black/60 mt-0.5">
              US Endowments, Foundations, Hospitals, Public &amp; Private DB Pensions, Insurance ($250M–$5B)
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2.5">
          <span className="text-[9px] uppercase tracking-[0.14em] border border-black/35 px-2 py-1 font-bold text-black/75">
            UNLISTED · US $250M–$5B
          </span>
          <button
            type="button"
            onClick={() => {
              loadSummaryAndRuns()
              if (tab === 'prospects') loadProspects()
              if (tab === 'insights') loadInsights()
              if (tab === 'competitors') loadCompetitors()
              if (tab === 'signals') loadEvents()
            }}
            className="btn-industrial px-3 py-1 text-[10px] uppercase tracking-[0.12em] font-bold bg-white text-black"
          >
            Refresh
          </button>
        </div>
      </header>

      <div className="flex-1 flex flex-col lg:flex-row min-h-0">
        {/* Left Sidebar (matches /engine 224px industrial column) */}
        <aside className="lg:w-56 lg:shrink-0 lg:sticky lg:top-0 lg:self-start lg:min-h-[calc(100dvh-130px)] border-b lg:border-b-0 lg:border-r border-black bg-white flex flex-col justify-between">
          <div>
            {/* Primary Nav */}
            <nav className="flex lg:flex-col overflow-x-auto lg:overflow-visible border-b border-black lg:border-b-0">
              {(
                [
                  { id: 'prospects', label: 'Prospects', count: summary?.total_institutions },
                  { id: 'insights', label: 'Insights', count: insightsData?.total_insights },
                  { id: 'competitors', label: 'Competitors', count: competitors.length || undefined },
                  { id: 'signals', label: 'Signals & Agents', count: summary?.total_events },
                ] as const
              ).map((item) => {
                const active = tab === item.id
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setTab(item.id)}
                    className={`px-4 py-2.5 text-left text-xs uppercase tracking-[0.12em] flex items-center justify-between gap-2 border-r lg:border-r-0 lg:border-b border-black/15 whitespace-nowrap cursor-pointer ${
                      active
                        ? 'bg-black/[0.04] text-black font-bold border-b-2 border-b-brand-orange lg:border-b-black/15 lg:border-l-[3px] lg:border-l-brand-orange'
                        : 'bg-white text-black/75 font-light hover:bg-black/[0.02] hover:text-black'
                    }`}
                  >
                    <span>{item.label}</span>
                    {item.count !== undefined && (
                      <span className={`text-[10px] tabular-nums ${active ? 'text-black font-bold' : 'text-black/45'}`}>
                        {item.count.toLocaleString()}
                      </span>
                    )}
                  </button>
                )
              })}
            </nav>

            {/* Live Oscillator Widget (desktop sidebar) */}
            <div className="hidden lg:block p-3">
              <AgentOscillator
                activeJobCount={activeJobCount}
                totalInstitutions={summary?.total_institutions || 0}
                enrichedCount={summary?.enriched_count || 0}
              />
            </div>
          </div>

          {/* Bottom Status */}
          <div className="hidden lg:block px-4 py-3 border-t border-black text-[10px] font-light text-black/60">
            <div className="uppercase tracking-[0.12em] font-bold text-black mb-0.5">
              byProforma · Multi-Agent
            </div>
            <div>Store: {summary?.backend || 'connecting...'}</div>
            <div>US E&amp;F · DB · Insurance</div>
          </div>
        </aside>

        {/* Main Content */}
        <main className="flex-1 min-w-0 p-4 sm:p-6 bg-white">
          {/* Compact Section Header */}
          <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-dashed border-black/40 mb-5">
            <div>
              <h1 className="text-sm font-bold uppercase tracking-[0.14em] mb-0!">
                {tab === 'prospects' && 'Institutional Prospect Database'}
                {tab === 'insights' && 'Multi-Year Competitive Insights & Peer Benchmarks'}
                {tab === 'competitors' && 'Service Provider & Competitor Landscape'}
                {tab === 'signals' && 'Market Signals & Multi-Agent Console'}
              </h1>
            </div>
            <div className="lg:hidden">
              <AgentOscillator
                compact
                activeJobCount={activeJobCount}
                totalInstitutions={summary?.total_institutions || 0}
                enrichedCount={summary?.enriched_count || 0}
              />
            </div>
          </div>

        {apiError && (
          <div className="border border-brand-orange p-3 mb-4 text-xs text-brand-orange font-bold">
            API Error: {apiError} — confirm the FastAPI server is running on NEXT_PUBLIC_API_URL (default localhost:8000).
          </div>
        )}

        {actionBanner && (
          <div className="border border-black bg-black/5 px-3 py-2 mb-4 text-xs flex items-center justify-between">
            <span>{actionBanner}</span>
            <button
              type="button"
              onClick={() => setActionBanner(null)}
              className="text-[10px] uppercase tracking-[0.12em] font-bold underline cursor-pointer"
            >
              Dismiss
            </button>
          </div>
        )}

        {/* ── VIEW 1: PROSPECTS ──────────────────────────────────────────── */}
        {tab === 'prospects' && (
          <div className="space-y-4">
            {/* KPI Strip */}
            <div className="grid grid-cols-2 md:grid-cols-4 border border-black divide-y md:divide-y-0 md:divide-x divide-black">
              <div className="p-3">
                <div className="text-[9px] uppercase tracking-[0.14em] text-black/60">Tracked Universe</div>
                <div className="text-xl font-bold tabular-nums mt-0.5">
                  {summary ? summary.total_institutions.toLocaleString() : '—'}
                </div>
                <div className="text-[10px] font-light text-black/60">US $250M–$5B institutions</div>
              </div>
              <div className="p-3">
                <div className="text-[9px] uppercase tracking-[0.14em] text-black/60">Combined AUM</div>
                <div className="text-xl font-bold tabular-nums mt-0.5">
                  {fmtUsd(summary?.total_aum_usd)}
                </div>
                <div className="text-[10px] font-light text-black/60">Verified from federal filings</div>
              </div>
              <div className="p-3">
                <div className="text-[9px] uppercase tracking-[0.14em] text-black/60">Deep Enriched</div>
                <div className="text-xl font-bold tabular-nums mt-0.5">
                  {summary ? summary.enriched_count.toLocaleString() : '—'}
                </div>
                <div className="text-[10px] font-light text-black/60">Filings + Serper PDF + Scoring</div>
              </div>
              <div className="p-3">
                <div className="text-[9px] uppercase tracking-[0.14em] text-black/60">Trade-Press Signals</div>
                <div className="text-xl font-bold tabular-nums mt-0.5 flex items-center gap-2">
                  <span>{summary ? summary.total_events.toLocaleString() : '—'}</span>
                  {(summary?.active_rfp_count || 0) > 0 && (
                    <span className="text-[10px] bg-brand-orange text-black px-1.5 py-0.5 uppercase tracking-[0.1em]">
                      {summary?.active_rfp_count} RFP
                    </span>
                  )}
                </div>
                <div className="text-[10px] font-light text-black/60">P&I · AI-CIO · FIN News · II</div>
              </div>
            </div>

            {/* Segment Composition Bar */}
            {summary && summary.total_institutions > 0 && (
              <div className="border border-black p-3">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5 text-[10px] uppercase tracking-[0.12em]">
                  <span className="font-bold">Universe Composition by Segment</span>
                  <div className="flex flex-wrap gap-3">
                    {Object.entries(summary.by_segment).map(([seg, st]) => (
                      <span key={seg} className="flex items-center gap-1.5 font-light tabular-nums">
                        <span
                          className="inline-block w-2 h-2 border border-black/40"
                          style={{ backgroundColor: SEGMENT_COLORS[seg] || PALETTE.slate }}
                        />
                        <strong className="font-bold">{SEGMENT_LABELS[seg] || seg}:</strong> {st.count.toLocaleString()} ({fmtUsd(st.total_aum_usd)})
                      </span>
                    ))}
                  </div>
                </div>
                <div className="flex h-2.5 w-full border border-black overflow-hidden">
                  {Object.entries(summary.by_segment).map(([seg, st]) => (
                    <div
                      key={seg}
                      style={{
                        width: `${(st.count / summary.total_institutions) * 100}%`,
                        backgroundColor: SEGMENT_COLORS[seg] || PALETTE.slate,
                      }}
                    />
                  ))}
                </div>
              </div>
            )}

            {/* Filter Toolbar */}
            <div className="border border-black p-3 space-y-2.5 bg-white">
              <div className="flex flex-wrap items-center gap-1.5">
                {SEGMENTS.map((s) => (
                  <button
                    key={s.key || 'all'}
                    type="button"
                    onClick={() => {
                      setSegment(s.key)
                      setOffset(0)
                    }}
                    className={`px-2.5 py-1 text-[10px] uppercase tracking-[0.12em] border cursor-pointer ${
                      segment === s.key
                        ? 'border-black bg-brand-orange text-black font-bold'
                        : 'border-black/30 bg-white text-black font-light hover:border-black'
                    }`}
                  >
                    {s.label}
                  </button>
                ))}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-12 gap-2 items-center">
                <input
                  type="text"
                  value={searchQ}
                  onChange={(e) => setSearchQ(e.target.value)}
                  placeholder="Search institution, OCIO, consultant, or manager (e.g. J.P. Morgan, Mercer, NEPC)..."
                  className="sm:col-span-5 border border-black px-2.5 py-1.5 text-xs bg-white"
                />
                <input
                  type="text"
                  value={stateFilter}
                  onChange={(e) => {
                    setStateFilter(e.target.value)
                    setOffset(0)
                  }}
                  placeholder="State"
                  maxLength={2}
                  className="sm:col-span-1 border border-black px-2 py-1.5 text-xs uppercase bg-white"
                />
                <select
                  value={sortBy}
                  onChange={(e) => {
                    setSortBy(e.target.value as 'aum_desc' | 'score_desc' | 'name_asc')
                    setOffset(0)
                  }}
                  className="sm:col-span-2 border border-black px-2 py-1.5 text-xs bg-white"
                >
                  <option value="score_desc">Sort: Opportunity Score</option>
                  <option value="aum_desc">Sort: AUM (High → Low)</option>
                  <option value="name_asc">Sort: Name (A → Z)</option>
                </select>
                <label className="sm:col-span-2 flex items-center gap-1.5 text-xs cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={enrichedOnly}
                    onChange={(e) => {
                      setEnrichedOnly(e.target.checked)
                      setOffset(0)
                    }}
                  />
                  <span>Enriched only</span>
                </label>
                <label className="sm:col-span-2 flex items-center gap-1.5 text-xs cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={rfpOnly}
                    onChange={(e) => {
                      setRfpOnly(e.target.checked)
                      setOffset(0)
                    }}
                  />
                  <span>Active RFP only</span>
                </label>
              </div>
            </div>

            {/* Prospects Table */}
            <div className="border border-black overflow-x-auto bg-white">
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b-2 border-black bg-white text-black text-left text-[9px] uppercase tracking-[0.12em]">
                    <th className="py-2 px-2.5 font-bold">Institution</th>
                    <th className="py-2 px-2 font-bold">Segment</th>
                    <th className="py-2 px-2 font-bold text-right">AUM</th>
                    <th className="py-2 px-2 font-bold text-right">Score</th>
                    <th className="py-2 px-2 font-bold">OCIO / Consultant</th>
                    <th className="py-2 px-2 font-bold">Managers & Fees</th>
                    <th className="py-2 px-2 font-bold">Allocation Mix</th>
                    <th className="py-2 px-2 font-bold text-right">Funding / Fee</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-black/15">
                  {loadingList && (
                    <tr>
                      <td colSpan={8} className="py-6 text-center text-xs font-light">
                        Loading prospects...
                      </td>
                    </tr>
                  )}
                  {!loadingList && institutions.length === 0 && (
                    <tr>
                      <td colSpan={8} className="py-6 text-center text-xs font-light">
                        No institutions match these filters. Try unchecking &ldquo;Enriched only&rdquo; to browse all 4,157 discovered prospects.
                      </td>
                    </tr>
                  )}
                  {!loadingList &&
                    institutions.map((inst) => {
                      const p = inst.profile
                      const alloc = Object.entries(p?.asset_allocation || {}).sort((a, b) => b[1] - a[1])
                      const mgrs = p?.incumbent_managers || []
                      return (
                        <tr
                          key={inst.id}
                          onClick={() => setSelectedId(inst.id)}
                          className="hover:bg-black/5 cursor-pointer align-top"
                        >
                          <td className="py-2 px-2.5 max-w-[260px]">
                            <div className="font-bold leading-snug">{inst.name}</div>
                            <div className="text-[10px] font-light text-black/60 flex items-center gap-1.5 mt-0.5">
                              <span>{[inst.city, inst.state].filter(Boolean).join(', ') || 'US'}</span>
                              {p?.active_rfp && (
                                <span className="bg-brand-orange text-black px-1 font-bold uppercase text-[8px] tracking-[0.1em]">
                                  RFP
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="py-2 px-2 whitespace-nowrap">
                            <div className="text-[10px] font-bold uppercase tracking-[0.06em]">
                              {SEGMENT_LABELS[inst.segment] || inst.segment}
                            </div>
                            <div className="text-[10px] font-light text-black/60 capitalize">
                              {fmtSubSegment(inst.sub_segment)}
                            </div>
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">
                            <div className="font-bold">{fmtUsd(inst.aum_usd)}</div>
                            <div className="text-[10px] font-light text-black/60">
                              {inst.aum_as_of_year ? `FY${inst.aum_as_of_year}` : ''}
                            </div>
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">
                            {inst.opportunity_score > 0 ? (
                              <span
                                className={
                                  inst.opportunity_score >= 50
                                    ? 'chip-gain px-1.5 py-0.5 font-bold inline-block'
                                    : 'font-bold'
                                }
                              >
                                {inst.opportunity_score.toFixed(0)}
                              </span>
                            ) : (
                              <span className="text-black/40">—</span>
                            )}
                          </td>
                          <td className="py-2 px-2 max-w-[190px]">
                            {p?.current_ocio && (
                              <div className="text-xs font-bold leading-snug">
                                <span className="text-[9px] uppercase bg-brand-orange text-black px-1 mr-1">OCIO</span>
                                {p.current_ocio}
                              </div>
                            )}
                            {p?.investment_consultant && (
                              <div className="text-xs font-light leading-snug mt-0.5">
                                <span className="text-[9px] uppercase border border-black px-1 mr-1 font-bold">CONS</span>
                                {p.investment_consultant}
                              </div>
                            )}
                            {!p?.current_ocio && !p?.investment_consultant && (
                              <span className="text-black/40 text-[11px]">—</span>
                            )}
                          </td>
                          <td className="py-2 px-2 max-w-[220px]">
                            {mgrs.length > 0 ? (
                              <div className="text-[11px] font-light leading-snug">
                                {mgrs
                                  .slice(0, 3)
                                  .map((m) => `${m.name}${m.fee_usd ? ` (${fmtUsd(m.fee_usd)})` : ''}`)
                                  .join(', ')}
                                {mgrs.length > 3 && (
                                  <span className="text-black/60">{` +${mgrs.length - 3}`}</span>
                                )}
                              </div>
                            ) : (
                              <span className="text-black/40 text-[11px]">—</span>
                            )}
                          </td>
                          <td className="py-2 px-2 min-w-[130px]">
                            {alloc.length > 0 ? (
                              <div>
                                <div className="flex h-2 w-full border border-black/70 overflow-hidden">
                                  {alloc.map(([k, pct]) => (
                                    <div
                                      key={k}
                                      style={{
                                        width: `${Math.max(2, pct)}%`,
                                        backgroundColor: ALLOC_COLORS[k] || PALETTE.slate,
                                      }}
                                    />
                                  ))}
                                </div>
                                <div className="text-[9px] font-light text-black/70 mt-0.5 truncate tabular-nums">
                                  {alloc
                                    .slice(0, 2)
                                    .map(([k, pct]) => `${k.replace(/_990/g, '').replace(/_/g, ' ')} ${pct.toFixed(0)}%`)
                                    .join(' · ')}
                                </div>
                              </div>
                            ) : (
                              <span className="text-black/40 text-[11px]">—</span>
                            )}
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums whitespace-nowrap">
                            {p?.funded_ratio_pct != null && (
                              <div className="font-bold">{p.funded_ratio_pct.toFixed(1)}% fnd</div>
                            )}
                            {p?.estimated_fee_bps != null && (
                              <div className="text-[10px] font-light text-black/70">
                                {p.estimated_fee_bps.toFixed(1)} bps
                              </div>
                            )}
                            {p?.funded_ratio_pct == null && p?.estimated_fee_bps == null && (
                              <span className="text-black/40">—</span>
                            )}
                          </td>
                        </tr>
                      )
                    })}
                </tbody>
              </table>
            </div>

            {/* Pagination */}
            <div className="flex items-center justify-between text-xs">
              <div className="font-light tabular-nums text-black/70">
                Showing {totalInst === 0 ? 0 : offset + 1}–{Math.min(offset + limit, totalInst)} of {totalInst.toLocaleString()} institutions
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - limit))}
                  className="btn-industrial px-2.5 py-1 text-[10px] uppercase tracking-[0.12em] font-bold bg-white disabled:opacity-40"
                >
                  Prev
                </button>
                <button
                  type="button"
                  disabled={offset + limit >= totalInst}
                  onClick={() => setOffset(offset + limit)}
                  className="btn-industrial px-2.5 py-1 text-[10px] uppercase tracking-[0.12em] font-bold bg-white disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          </div>
        )}

        {/* ── VIEW 2: INSIGHTS & PEER BENCHMARKS ─────────────────────────── */}
        {tab === 'insights' && (
          <div className="space-y-5">
            {/* Cross-Sectional Peer Benchmarks Table */}
            <section className="space-y-2">
              <div className="text-[10px] uppercase tracking-[0.14em] font-bold">
                Segment Peer Benchmarks (Multi-Year Filing Cohort)
              </div>
              <div className="border border-black overflow-x-auto bg-white">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b-2 border-black bg-white text-black text-left text-[9px] uppercase tracking-[0.12em]">
                      <th className="py-2 px-2.5 font-bold">Segment</th>
                      <th className="py-2 px-2 font-bold text-right">Enriched Peers</th>
                      <th className="py-2 px-2 font-bold text-right">Median Fee Bps</th>
                      <th className="py-2 px-2 font-bold text-right">75th Pct Fee</th>
                      <th className="py-2 px-2 font-bold text-right">Median Return / Yield</th>
                      <th className="py-2 px-2 font-bold text-right">Median Funded</th>
                      <th className="py-2 px-2 font-bold text-right">Median Alts</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-black/15">
                    {['endowment_foundation', 'private_db', 'public_db', 'insurance'].map((segKey) => {
                      const b = insightsData?.peer_benchmarks?.[segKey]
                      return (
                        <tr key={segKey}>
                          <td className="py-2 px-2.5 font-bold">{SEGMENT_LABELS[segKey]}</td>
                          <td className="py-2 px-2 text-right tabular-nums">{b?.peer_count ?? 0}</td>
                          <td className="py-2 px-2 text-right tabular-nums">
                            {b?.median_fee_bps != null ? `${b.median_fee_bps.toFixed(1)} bps` : '—'}
                            {b?.fee_benchmark_source === 'reference_baseline' && (
                              <span className="text-[9px] text-black/45 ml-1">ref</span>
                            )}
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums">
                            {b?.p75_fee_bps != null ? `${b.p75_fee_bps.toFixed(1)} bps` : '—'}
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums font-bold">
                            {segKey === 'insurance'
                              ? b?.median_net_inv_yield_pct != null
                                ? `${b.median_net_inv_yield_pct.toFixed(2)}% yld`
                                : '—'
                              : b?.median_return_pct != null
                                ? `${b.median_return_pct.toFixed(1)}%`
                                : '—'}
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums">
                            {b?.median_funded_pct != null ? `${b.median_funded_pct.toFixed(1)}%` : '—'}
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums">
                            {b?.median_alts_pct != null ? `${b.median_alts_pct.toFixed(1)}%` : '—'}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            {/* Insight Filters */}
            <section className="border border-black p-3 bg-white space-y-2.5">
              <div className="flex flex-wrap items-center gap-1.5">
                {[
                  { k: '', l: 'All Insights' },
                  { k: 'performance', l: 'Performance Lag' },
                  { k: 'fees', l: 'High / Rising Fees' },
                  { k: 'provider_churn', l: 'Provider Churn' },
                  { k: 'tenure_stale', l: 'Stale Tenure' },
                  { k: 'funding_inflection', l: 'Funding / Yield' },
                  { k: 'allocation_gap', l: 'Allocation Gap' },
                ].map((c) => {
                  const cnt = c.k ? insightsData?.counts_by_category?.[c.k] : insightsData?.total_insights
                  return (
                    <button
                      key={c.k || 'all'}
                      type="button"
                      onClick={() => setInsightCategory(c.k)}
                      className={`px-2.5 py-1 text-[10px] uppercase tracking-[0.12em] border cursor-pointer ${
                        insightCategory === c.k
                          ? 'border-black bg-brand-orange text-black font-bold'
                          : 'border-black/30 bg-white text-black font-light hover:border-black'
                      }`}
                    >
                      {c.l}
                      {cnt !== undefined ? ` (${cnt})` : ''}
                    </button>
                  )
                })}
              </div>

              <div className="flex flex-wrap items-center gap-2 text-xs">
                <select
                  value={insightSeverity}
                  onChange={(e) => setInsightSeverity(e.target.value)}
                  className="border border-black px-2 py-1 text-xs bg-white"
                >
                  <option value="">All Severities</option>
                  <option value="high">High Priority Only</option>
                  <option value="medium">Medium Priority Only</option>
                </select>
                <select
                  value={insightSegment}
                  onChange={(e) => setInsightSegment(e.target.value)}
                  className="border border-black px-2 py-1 text-xs bg-white"
                >
                  <option value="">All Segments</option>
                  <option value="endowment_foundation">E&amp;F / Hospitals</option>
                  <option value="private_db">Private DB</option>
                  <option value="public_db">Public DB</option>
                  <option value="insurance">Insurance</option>
                </select>
                <span className="text-[11px] font-light text-black/60 ml-auto tabular-nums">
                  {insightsData?.items.length ?? 0} actionable insights
                </span>
              </div>
            </section>

            {/* Insights Feed */}
            <section className="border border-black divide-y divide-black/15 bg-white">
              {(insightsData?.items || []).map((ins) => (
                <div
                  key={`${ins.institution_id}-${ins.id}`}
                  onClick={() => ins.institution_id && setSelectedId(ins.institution_id)}
                  className="p-3.5 hover:bg-black/[0.03] cursor-pointer flex flex-col sm:flex-row sm:items-start justify-between gap-3"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={
                          ins.severity === 'high'
                            ? 'bg-brand-orange text-black px-1.5 py-0.5 text-[9px] uppercase tracking-[0.1em] font-bold'
                            : 'border border-black px-1.5 py-0.5 text-[9px] uppercase tracking-[0.1em] font-bold'
                        }
                      >
                        {ins.severity}
                      </span>
                      <span className="text-[9px] uppercase tracking-[0.12em] font-bold text-black/60">
                        {INSIGHT_CATEGORY_LABELS[ins.category] || ins.category}
                      </span>
                      <span className="text-xs font-bold">
                        {ins.institution_name}
                      </span>
                      <span className="text-[10px] font-light text-black/60">
                        {SEGMENT_LABELS[ins.segment || ''] || ins.segment}
                        {ins.state ? ` · ${ins.state}` : ''}
                      </span>
                    </div>
                    <div className="text-xs font-bold text-black">{ins.headline}</div>
                    <div className="text-xs font-light text-black/75 leading-relaxed">{ins.detail}</div>
                    <div className="text-[10px] font-light text-black/55 flex flex-wrap gap-3 pt-0.5">
                      {ins.current_ocio && <span>OCIO: <strong className="font-bold text-black/80">{ins.current_ocio}</strong></span>}
                      {ins.investment_consultant && <span>Consultant: <strong className="font-bold text-black/80">{ins.investment_consultant}</strong></span>}
                      {ins.years_analyzed && <span>Window: {ins.years_analyzed} ({ins.years_of_history || 1} yrs)</span>}
                    </div>
                  </div>
                  <div className="sm:text-right shrink-0 tabular-nums">
                    <div className="text-xs font-bold">{fmtUsd(ins.aum_usd)}</div>
                    {ins.opportunity_score ? (
                      <div className="mt-1">
                        <span className={ins.opportunity_score >= 55 ? 'chip-gain px-1.5 py-0.5 text-[10px] font-bold' : 'text-[10px] font-light text-black/60'}>
                          Score {ins.opportunity_score.toFixed(0)}
                        </span>
                      </div>
                    ) : null}
                  </div>
                </div>
              ))}
              {(!insightsData || insightsData.items.length === 0) && (
                <div className="p-6 text-xs font-light text-center text-black/60">
                  No insights generated yet for this filter — run a Stage 2 Enrichment batch in Signals &amp; Agents to analyze multi-year filings.
                </div>
              )}
            </section>
          </div>
        )}

        {/* ── VIEW 3: COMPETITORS (REVERSE-INDEXED BY PROVIDER) ──────────── */}
        {tab === 'competitors' && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            {/* Left List */}
            <div className="lg:col-span-5 space-y-3">
              <div className="flex gap-2">
                <input
                  type="text"
                  value={compSearch}
                  onChange={(e) => setCompSearch(e.target.value)}
                  placeholder="Filter provider (e.g. J.P. Morgan, Mercer, WTW, NEPC)..."
                  className="flex-1 border border-black px-2.5 py-1.5 text-xs bg-white"
                />
                <select
                  value={compRole}
                  onChange={(e) => setCompRole(e.target.value)}
                  className="border border-black px-2 py-1.5 text-xs bg-white"
                >
                  <option value="">All Roles</option>
                  <option value="ocio">OCIO</option>
                  <option value="consultant">Consultant</option>
                  <option value="manager">Manager</option>
                  <option value="custodian">Custodian</option>
                </select>
              </div>

              <div className="border border-black divide-y divide-black/15 max-h-[68vh] overflow-y-auto bg-white">
                {filteredCompetitors.map((c) => {
                  const active = activeCompetitor?.name === c.name
                  return (
                    <button
                      key={c.name}
                      type="button"
                      onClick={() => setSelectedComp(c.name)}
                      className={`w-full text-left px-3 py-2.5 flex items-center justify-between gap-3 cursor-pointer ${
                        active
                          ? 'bg-black/[0.04] text-black border-l-[3px] border-l-brand-orange'
                          : 'bg-white text-black hover:bg-black/[0.02]'
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="text-xs font-bold truncate">{c.name}</div>
                        <div className="text-[10px] uppercase tracking-[0.1em] mt-0.5 text-black/60">
                          {c.roles.join(' · ')}
                        </div>
                      </div>
                      <div className="text-right tabular-nums shrink-0">
                        <div className="text-xs font-bold">{c.mandate_count} mandates</div>
                        <div className="text-[10px] text-black/60">
                          {fmtUsd(c.total_aum_usd)}
                        </div>
                      </div>
                    </button>
                  )
                })}
                {filteredCompetitors.length === 0 && (
                  <div className="p-4 text-xs font-light text-center">No providers matched.</div>
                )}
              </div>
            </div>

            {/* Right Detail */}
            <div className="lg:col-span-7">
              {activeCompetitor ? (
                <div className="border border-black p-4 space-y-4">
                  <div className="flex flex-wrap items-start justify-between gap-3 pb-3 border-b border-black">
                    <div>
                      <div className="text-[10px] uppercase tracking-[0.14em] text-black/60">
                        {activeCompetitor.roles.join(' / ')}
                      </div>
                      <h2 className="text-base font-bold mb-0! mt-0.5">{activeCompetitor.name}</h2>
                    </div>
                    <div className="flex gap-4 text-right tabular-nums">
                      <div>
                        <div className="text-[9px] uppercase tracking-[0.12em] text-black/60">Mandates</div>
                        <div className="text-base font-bold">{activeCompetitor.mandate_count}</div>
                      </div>
                      <div>
                        <div className="text-[9px] uppercase tracking-[0.12em] text-black/60">Client AUM</div>
                        <div className="text-base font-bold">{fmtUsd(activeCompetitor.total_aum_usd)}</div>
                      </div>
                      <div>
                        <div className="text-[9px] uppercase tracking-[0.12em] text-black/60">Disclosed Fees</div>
                        <div className="text-base font-bold">{fmtUsd(activeCompetitor.total_fees_usd)}</div>
                      </div>
                    </div>
                  </div>

                  <div className="overflow-x-auto border border-black bg-white">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b-2 border-black bg-white text-black text-left text-[9px] uppercase tracking-[0.12em]">
                          <th className="py-1.5 px-2 font-bold">Client Institution</th>
                          <th className="py-1.5 px-2 font-bold">Segment</th>
                          <th className="py-1.5 px-2 font-bold">Role</th>
                          <th className="py-1.5 px-2 font-bold">DOL Codes</th>
                          <th className="py-1.5 px-2 font-bold text-right">Client AUM</th>
                          <th className="py-1.5 px-2 font-bold text-right">Disclosed Fee</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-black/15">
                        {activeCompetitor.clients.map((cl) => (
                          <tr
                            key={cl.id}
                            onClick={() => setSelectedId(cl.id)}
                            className="hover:bg-black/5 cursor-pointer"
                          >
                            <td className="py-1.5 px-2 font-bold">
                              {cl.name}
                              {cl.state && <span className="text-[10px] font-light text-black/60">{` (${cl.state})`}</span>}
                            </td>
                            <td className="py-1.5 px-2 text-[10px] uppercase">
                              {SEGMENT_LABELS[cl.segment] || cl.segment}
                            </td>
                            <td className="py-1.5 px-2 uppercase text-[10px]">{cl.role}</td>
                            <td className="py-1.5 px-2 tabular-nums text-[10px] font-light">
                              {cl.service_codes && cl.service_codes.length ? cl.service_codes.join(', ') : '—'}
                            </td>
                            <td className="py-1.5 px-2 text-right tabular-nums font-bold">{fmtUsd(cl.aum_usd)}</td>
                            <td className="py-1.5 px-2 text-right tabular-nums font-bold">
                              {cl.fee_usd ? fmtUsd(cl.fee_usd) : '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : (
                <div className="border border-black p-6 text-xs font-light">
                  Select a provider on the left to view matched client mandates.
                </div>
              )}
            </div>
          </div>
        )}

        {/* ── VIEW 3: SIGNALS & MULTI-AGENT CONSOLE ──────────────────────── */}
        {tab === 'signals' && (
          <div className="space-y-6">
            {/* Agent Runner Controls */}
            <section className="border border-black p-4">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                <div>
                  <div className="text-xs font-bold uppercase tracking-[0.12em]">
                    Multi-Agent Pipeline Controls
                  </div>
                  <div className="text-[11px] font-light text-black/60">
                    Dispatch Stage 1 Scouts, Stage 2 Filing/Serper/PDF Enrichment, or Trade-Press Headline Sweeps
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => runAction('Stage 1 Universe Scouts (All 4 Segments)', () => triggerScouts())}
                  className="btn-industrial px-3 py-1.5 text-[10px] uppercase tracking-[0.12em] font-bold bg-white text-black"
                >
                  Run Stage 1 Scouts
                </button>
                <button
                  type="button"
                  onClick={() => runAction('Trade-Press Headline Sweep (P&I / AI-CIO / FIN News)', () => triggerMarketSweep())}
                  className="btn-industrial px-3 py-1.5 text-[10px] uppercase tracking-[0.12em] font-bold bg-white text-black"
                >
                  Run Trade-Press Sweep
                </button>

                <div className="flex items-center gap-1.5 border border-black px-2 py-1">
                  <select
                    value={enrichSegment}
                    onChange={(e) => setEnrichSegment(e.target.value)}
                    className="text-xs bg-white outline-none"
                  >
                    <option value="">All Segments</option>
                    <option value="endowment_foundation">E&F / Hospitals</option>
                    <option value="private_db">Private DB</option>
                    <option value="public_db">Public DB</option>
                    <option value="insurance">Insurance</option>
                  </select>
                  <input
                    type="number"
                    min={1}
                    max={100}
                    value={enrichLimit}
                    onChange={(e) => setEnrichLimit(Math.max(1, Number(e.target.value) || 10))}
                    className="w-14 border-l border-black/30 pl-2 text-xs tabular-nums outline-none"
                    title="Institutions per segment"
                  />
                  <button
                    type="button"
                    onClick={() =>
                      runAction(`Stage 2 Deep Enrichment (top ${enrichLimit}/seg)`, () =>
                        triggerEnrich({
                          segments: enrichSegment ? [enrichSegment] : undefined,
                          per_segment_limit: enrichLimit,
                        })
                      )
                    }
                    className="btn-industrial btn-primary px-3 py-1 text-[10px] uppercase tracking-[0.12em] font-bold"
                  >
                    Enrich Batch
                  </button>
                </div>
              </div>
            </section>

            {/* Trade-Press Signal Feed */}
            <section className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs font-bold uppercase tracking-[0.12em]">
                  Trade-Press & RFP Headline Feed ({events.length})
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {[
                    { k: '', l: 'All' },
                    { k: 'rfp', l: 'RFP' },
                    { k: 'ocio_hire', l: 'OCIO Hire' },
                    { k: 'consultant_hire', l: 'Consultant' },
                    { k: 'termination', l: 'Termination' },
                    { k: 'cio_change', l: 'CIO Move' },
                  ].map((f) => (
                    <button
                      key={f.k || 'all'}
                      type="button"
                      onClick={() => setEventTypeFilter(f.k)}
                      className={`px-2 py-0.5 text-[10px] uppercase tracking-[0.1em] border cursor-pointer ${
                        eventTypeFilter === f.k
                          ? 'border-black bg-brand-orange text-black font-bold'
                          : 'border-black/30 bg-white text-black font-light hover:border-black'
                      }`}
                    >
                      {f.l}
                    </button>
                  ))}
                </div>
              </div>

              <div className="border border-black divide-y divide-black/15">
                {events.map((ev) => (
                  <div key={ev.id} className="p-3 flex flex-col sm:flex-row sm:items-baseline justify-between gap-2 text-xs">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2 mb-1">
                        <span
                          className={
                            ev.event_type === 'rfp'
                              ? 'bg-brand-orange text-black px-1.5 py-0.5 text-[9px] uppercase tracking-[0.1em] font-bold'
                              : ev.event_type === 'ocio_hire'
                                ? 'chip-gain px-1.5 py-0.5 text-[9px] uppercase tracking-[0.1em] font-bold'
                                : 'border border-black px-1.5 py-0.5 text-[9px] uppercase tracking-[0.1em] font-bold'
                          }
                        >
                          {ev.event_type.replace('_', ' ')}
                        </span>
                        <span className="text-[10px] font-light text-black/60">
                          {ev.source_publication || 'News'}
                        </span>
                        {ev.institution_id && (
                          <button
                            type="button"
                            onClick={() => setSelectedId(ev.institution_id || null)}
                            className="text-[10px] font-bold underline cursor-pointer"
                          >
                            {ev.institution_name}
                          </button>
                        )}
                        {ev.entities_mentioned && ev.entities_mentioned.length > 0 && (
                          <span className="text-[10px] font-light text-black/70">
                            [{ev.entities_mentioned.join(', ')}]
                          </span>
                        )}
                      </div>
                      <div className="font-bold">
                        {ev.source_url ? (
                          <a href={ev.source_url} target="_blank" rel="noreferrer">
                            {ev.headline}
                          </a>
                        ) : (
                          ev.headline
                        )}
                      </div>
                    </div>
                    <div className="text-[10px] font-light tabular-nums text-black/60 shrink-0">
                      {ev.published_date || '—'}
                    </div>
                  </div>
                ))}
                {events.length === 0 && (
                  <div className="p-4 text-xs font-light text-center">No events found for this filter.</div>
                )}
              </div>
            </section>

            {/* Agent Run History */}
            <section className="space-y-2">
              <div className="text-xs font-bold uppercase tracking-[0.12em]">
                Recent Agent Execution Log
              </div>
              <div className="border border-black overflow-x-auto bg-white">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b-2 border-black bg-white text-black text-left text-[9px] uppercase tracking-[0.12em]">
                      <th className="py-1.5 px-2 font-bold">Agent</th>
                      <th className="py-1.5 px-2 font-bold">Stage</th>
                      <th className="py-1.5 px-2 font-bold">Status</th>
                      <th className="py-1.5 px-2 font-bold text-right">Processed</th>
                      <th className="py-1.5 px-2 font-bold text-right">Upserted</th>
                      <th className="py-1.5 px-2 font-bold">Started</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-black/15">
                    {runs.map((r) => (
                      <tr key={r.id}>
                        <td className="py-1.5 px-2 font-bold">{r.agent_name}</td>
                        <td className="py-1.5 px-2 uppercase text-[10px]">{r.stage}</td>
                        <td className="py-1.5 px-2">
                          <span
                            className={
                              r.status === 'completed'
                                ? 'chip-gain px-1.5 text-[10px] uppercase font-bold'
                                : r.status === 'running'
                                  ? 'bg-brand-orange text-black px-1.5 text-[10px] uppercase font-bold'
                                  : 'text-brand-orange text-[10px] uppercase font-bold'
                            }
                          >
                            {r.status}
                          </span>
                        </td>
                        <td className="py-1.5 px-2 text-right tabular-nums">{r.items_processed.toLocaleString()}</td>
                        <td className="py-1.5 px-2 text-right tabular-nums font-bold">{r.items_upserted.toLocaleString()}</td>
                        <td className="py-1.5 px-2 text-[10px] font-light tabular-nums text-black/70">
                          {r.started_at ? r.started_at.slice(0, 19).replace('T', ' ') : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        )}
        </main>
      </div>

      {/* Slide-Over Dossier Drawer */}
      <DossierDrawer
        institutionId={selectedId}
        onClose={() => setSelectedId(null)}
        onEnrichTriggered={loadSummaryAndRuns}
      />
    </div>
  )
}
