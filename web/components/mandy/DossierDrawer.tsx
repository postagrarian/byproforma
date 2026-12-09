'use client'

import { useCallback, useEffect, useState } from 'react'
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import {
  ALLOC_COLORS,
  INSIGHT_CATEGORY_LABELS,
  MandyDossier,
  SEGMENT_LABELS,
  fmtSubSegment,
  fmtUsd,
  getActiveJobs,
  getInstitutionDossier,
  triggerDeepDive,
} from '@/lib/mandyApi'

interface DossierDrawerProps {
  institutionId: string | null
  onClose: () => void
  onSelectInstitution?: (id: string) => void
  onEnrichTriggered?: () => void
}

export default function DossierDrawer({
  institutionId,
  onClose,
  onSelectInstitution,
  onEnrichTriggered,
}: DossierDrawerProps) {
  const [dossier, setDossier] = useState<MandyDossier | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [deepDiving, setDeepDiving] = useState(false)
  const [showDeepDiveForm, setShowDeepDiveForm] = useState(false)
  const [websiteInput, setWebsiteInput] = useState('')
  const [customQueryInput, setCustomQueryInput] = useState('')
  const [includeRelated, setIncludeRelated] = useState(true)
  const [showFidelityDetail, setShowFidelityDetail] = useState(false)

  const loadDossier = useCallback(async (id: string) => {
    setLoading(true)
    setError(null)
    try {
      const d = await getInstitutionDossier(id)
      setDossier(d)
      setWebsiteInput(d.institution.website || '')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load dossier')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!institutionId) {
      setDossier(null)
      setDeepDiving(false)
      setShowDeepDiveForm(false)
      setShowFidelityDetail(false)
      return
    }
    loadDossier(institutionId)
  }, [institutionId, loadDossier])

  useEffect(() => {
    if (!institutionId) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [institutionId, onClose])

  // Poll `/jobs` while deep-dive runs and auto-refresh dossier when complete
  useEffect(() => {
    if (!deepDiving || !institutionId) return
    let cancelled = false
    const id = window.setInterval(async () => {
      try {
        const { active_jobs } = await getActiveJobs()
        const stillRunning = active_jobs.some(
          (j) => j.includes(institutionId) || j === 'enrich:batch'
        )
        if (!stillRunning && !cancelled) {
          setDeepDiving(false)
          setShowDeepDiveForm(false)
          await loadDossier(institutionId)
          onEnrichTriggered?.()
        }
      } catch {
        // ignore transient poll errors
      }
    }, 2000)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [deepDiving, institutionId, loadDossier, onEnrichTriggered])

  if (!institutionId) return null

  const handleLaunchDeepDive = async () => {
    setDeepDiving(true)
    setError(null)
    try {
      await triggerDeepDive(institutionId, {
        website_url: websiteInput.trim() || undefined,
        custom_query: customQueryInput.trim() || undefined,
        include_related: includeRelated,
      })
      onEnrichTriggered?.()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to launch Deep Dive')
      setDeepDiving(false)
    }
  }

  const inst = dossier?.institution
  const prof = dossier?.profile
  const bench = prof?.peer_benchmarks
  const fidelity = dossier?.fidelity || inst?.fidelity
  const bundle = dossier?.bundle || inst?.bundle
  const related = dossier?.related_entities || []
  const allocEntries = Object.entries(prof?.asset_allocation || {}).sort((a, b) => b[1] - a[1])
  const managers = prof?.incumbent_managers || []
  const citations = prof?.citations || []
  const events = dossier?.events || []
  const contacts = dossier?.contacts || []
  const insights = prof?.insights || []
  const historyAsc = [...(prof?.historical_filings || [])].sort((a, b) => a.year - b.year)
  const historyDesc = [...historyAsc].reverse()

  const chartSeries = historyAsc.map((h) => ({
    year: String(h.year),
    aumB: h.aum_usd ? Number((h.aum_usd / 1e9).toFixed(3)) : null,
    ret: h.return_pct ?? h.net_inv_yield_pct ?? null,
  }))

  const feeDelta =
    prof?.estimated_fee_bps != null && bench?.median_fee_bps != null
      ? Number((prof.estimated_fee_bps - bench.median_fee_bps).toFixed(1))
      : null

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/40 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <aside
        className="w-full max-w-3xl bg-slate-50 border-l border-slate-200 h-full overflow-y-auto flex flex-col shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Sticky Drawer Header */}
        <div className="sticky top-0 z-10 bg-slate-900 text-white px-5 py-4 border-b border-slate-800 space-y-3">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <div className="text-[11px] uppercase tracking-wider font-medium text-slate-400">
                {inst
                  ? `${SEGMENT_LABELS[inst.segment] || inst.segment} · ${fmtSubSegment(inst.sub_segment)}`
                  : 'INSTITUTIONAL DOSSIER'}
              </div>
              <h2 className="text-lg font-semibold leading-snug mb-0! mt-0.5 text-white truncate">
                {inst?.name || 'Loading institutional profile...'}
              </h2>
              {inst && (
                <div className="text-xs text-slate-300 mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5">
                  <span>{[inst.city, inst.state].filter(Boolean).join(', ') || 'US'}</span>
                  {inst.ein && <span className="tabular-nums text-slate-400">EIN {inst.ein}</span>}
                  {inst.cik && <span className="tabular-nums text-slate-400">CIK {inst.cik}</span>}
                  {inst.dol_plan_num && (
                    <span className="tabular-nums text-slate-400">PN {inst.dol_plan_num}</span>
                  )}
                  {inst.website && (
                    <a
                      href={inst.website}
                      target="_blank"
                      rel="noreferrer"
                      className="text-sky-300 hover:text-sky-200 no-underline! hover:underline!"
                    >
                      Website ↗
                    </a>
                  )}
                </div>
              )}
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={() => setShowDeepDiveForm((v) => !v)}
                disabled={deepDiving}
                className="px-3 py-1.5 rounded-md bg-emerald-500 hover:bg-emerald-400 disabled:opacity-60 text-slate-950 text-xs font-semibold cursor-pointer"
              >
                {deepDiving ? 'Deep Diving...' : 'Deep Dive'}
              </button>
              <button
                type="button"
                onClick={onClose}
                className="px-3 py-1.5 rounded-md border border-slate-700 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium cursor-pointer"
              >
                Close
              </button>
            </div>
          </div>

          {/* Targeted Deep Dive Panel */}
          {(showDeepDiveForm || deepDiving) && (
            <div className="rounded-lg bg-slate-800/90 border border-slate-700 p-3 space-y-2.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-white">
                  Targeted Deep Dive — Website Crawl, Filings, PDFs &amp; News
                </span>
                {deepDiving && (
                  <span className="inline-flex items-center gap-1.5 text-emerald-300 font-medium">
                    <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
                    Scanning filings &amp; site...
                  </span>
                )}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div>
                  <label className="block text-[10px] uppercase tracking-wider text-slate-400 mb-1">
                    Institution Website URL
                  </label>
                  <input
                    type="text"
                    value={websiteInput}
                    onChange={(e) => setWebsiteInput(e.target.value)}
                    placeholder="https://endowment.example.org"
                    disabled={deepDiving}
                    className="w-full rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-xs text-white placeholder:text-slate-500 focus:border-emerald-400 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-[10px] uppercase tracking-wider text-slate-400 mb-1">
                    Custom Search Focus (optional)
                  </label>
                  <input
                    type="text"
                    value={customQueryInput}
                    onChange={(e) => setCustomQueryInput(e.target.value)}
                    placeholder='e.g. "investment committee" OR "IPS"'
                    disabled={deepDiving}
                    className="w-full rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-xs text-white placeholder:text-slate-500 focus:border-emerald-400 focus:outline-none"
                  />
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                {related.length > 0 ? (
                  <label className="flex items-center gap-1.5 text-slate-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={includeRelated}
                      onChange={(e) => setIncludeRelated(e.target.checked)}
                      disabled={deepDiving}
                      className="rounded border-slate-600"
                    />
                    <span>
                      Include {related.length} bundled sibling entit{related.length === 1 ? 'y' : 'ies'}
                    </span>
                  </label>
                ) : (
                  <span className="text-[11px] text-slate-400">
                    Crawls up to 6 site subpages, 4 PDFs, full 990/5500/10-K history &amp; news
                  </span>
                )}
                <button
                  type="button"
                  onClick={handleLaunchDeepDive}
                  disabled={deepDiving}
                  className="px-3 py-1.5 rounded bg-emerald-500 hover:bg-emerald-400 disabled:opacity-60 text-slate-950 font-semibold cursor-pointer"
                >
                  {deepDiving ? 'Running Deep Dive...' : 'Launch Deep Dive'}
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Body */}
        <div className="p-5 space-y-5 flex-1">
          {loading && (
            <div className="bg-white border border-slate-200 rounded-lg p-6 text-xs text-slate-500">
              Loading institutional dossier...
            </div>
          )}
          {error && (
            <div className="bg-rose-50 border border-rose-200 rounded-lg p-3 text-xs font-medium text-rose-800">
              {error}
            </div>
          )}

          {inst && (
            <>
              {/* Key Metrics Strip (including Data Fidelity) */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
                <div className="bg-white border border-slate-200 rounded-lg p-3">
                  <div className="text-[10px] uppercase tracking-wider text-slate-500 font-medium">
                    AUM ({inst.aum_as_of_year || 'Latest'})
                  </div>
                  <div className="text-base font-semibold text-slate-900 tabular-nums mt-0.5">
                    {fmtUsd(inst.aum_usd)}
                  </div>
                  {bundle && bundle.bundle_count > 1 && (
                    <div className="text-[10px] text-indigo-700 font-medium tabular-nums">
                      Bundle: {fmtUsd(bundle.bundle_aum_usd)}
                    </div>
                  )}
                </div>

                <div className="bg-white border border-slate-200 rounded-lg p-3">
                  <div className="text-[10px] uppercase tracking-wider text-slate-500 font-medium">
                    Opp. Score
                  </div>
                  <div className="mt-0.5 flex items-center gap-1.5">
                    <span
                      className={`text-base font-semibold tabular-nums ${
                        inst.opportunity_score >= 60 ? 'text-emerald-700' : 'text-slate-900'
                      }`}
                    >
                      {inst.opportunity_score.toFixed(0)}/100
                    </span>
                    {prof?.active_rfp && (
                      <span className="bg-amber-100 text-amber-900 border border-amber-300 px-1 py-0.5 rounded text-[9px] font-semibold uppercase">
                        RFP
                      </span>
                    )}
                  </div>
                </div>

                <button
                  type="button"
                  onClick={() => setShowFidelityDetail((v) => !v)}
                  className="bg-white border border-slate-200 hover:border-slate-400 rounded-lg p-3 text-left cursor-pointer"
                  title="Click to inspect data fidelity breakdown"
                >
                  <div className="text-[10px] uppercase tracking-wider text-slate-500 font-medium flex items-center justify-between">
                    <span>Data Fidelity</span>
                    <span className="text-[9px] text-slate-400">details ▾</span>
                  </div>
                  <div className="mt-0.5 flex items-center gap-1.5">
                    <span className="text-base font-semibold tabular-nums text-slate-900">
                      {fidelity ? `${fidelity.score.toFixed(0)}/100` : '—'}
                    </span>
                    {fidelity && (
                      <span
                        className={`px-1.5 py-0.5 rounded text-[9px] font-semibold uppercase ${
                          fidelity.grade === 'High'
                            ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                            : fidelity.grade === 'Moderate'
                              ? 'bg-sky-50 text-sky-700 border border-sky-200'
                              : 'bg-slate-100 text-slate-600 border border-slate-200'
                        }`}
                      >
                        {fidelity.grade}
                      </span>
                    )}
                  </div>
                </button>

                <div className="bg-white border border-slate-200 rounded-lg p-3">
                  <div className="text-[10px] uppercase tracking-wider text-slate-500 font-medium">
                    {prof?.funded_ratio_pct != null
                      ? 'Funded Ratio'
                      : prof?.net_inv_yield_pct != null
                        ? 'Net Inv Yield'
                        : 'Spending Rate'}
                  </div>
                  <div className="text-base font-semibold text-slate-900 tabular-nums mt-0.5">
                    {prof?.funded_ratio_pct != null
                      ? `${prof.funded_ratio_pct.toFixed(1)}%`
                      : prof?.net_inv_yield_pct != null
                        ? `${prof.net_inv_yield_pct.toFixed(2)}%`
                        : prof?.spending_rate_pct != null
                          ? `${prof.spending_rate_pct.toFixed(2)}%`
                          : '—'}
                  </div>
                  {prof?.funded_ratio_pct != null && bench?.median_funded_pct != null && (
                    <div className="text-[10px] text-slate-500 tabular-nums">
                      Peer: {bench.median_funded_pct.toFixed(1)}%
                    </div>
                  )}
                </div>

                <div className="bg-white border border-slate-200 rounded-lg p-3">
                  <div className="text-[10px] uppercase tracking-wider text-slate-500 font-medium">
                    Disclosed Fees
                  </div>
                  <div className="text-base font-semibold text-slate-900 tabular-nums mt-0.5">
                    {prof?.estimated_fee_bps != null
                      ? `${prof.estimated_fee_bps.toFixed(1)} bps`
                      : prof?.total_fees_usd
                        ? fmtUsd(prof.total_fees_usd)
                        : '—'}
                  </div>
                  {feeDelta != null ? (
                    <div
                      className={`text-[10px] font-medium tabular-nums ${
                        feeDelta > 5 ? 'text-amber-700' : 'text-slate-500'
                      }`}
                    >
                      {feeDelta > 0 ? '+' : ''}
                      {feeDelta} vs peer
                    </div>
                  ) : prof?.total_fees_usd ? (
                    <div className="text-[10px] text-slate-500 tabular-nums">
                      {fmtUsd(prof.total_fees_usd)}/yr
                    </div>
                  ) : null}
                </div>
              </div>

              {/* Expandable Data Fidelity Breakdown */}
              {showFidelityDetail && fidelity && (
                <section className="bg-white border border-slate-300 rounded-lg p-4 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] uppercase tracking-wider font-semibold text-slate-800">
                      Data Fidelity Breakdown — {fidelity.grade} ({fidelity.score.toFixed(0)}/100)
                    </span>
                    <span className="text-[11px] text-slate-500">{fidelity.summary}</span>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    {fidelity.factors.map((f) => (
                      <div key={f.factor} className="border border-slate-200 rounded p-2.5 text-xs">
                        <div className="flex items-center justify-between font-semibold text-slate-900">
                          <span>{f.factor}</span>
                          <span className="tabular-nums">
                            {f.points}/{f.max_points}
                          </span>
                        </div>
                        <div className="h-1.5 w-full bg-slate-100 rounded-full overflow-hidden my-1.5">
                          <div
                            className="h-full bg-slate-800 rounded-full"
                            style={{ width: `${(f.points / f.max_points) * 100}%` }}
                          />
                        </div>
                        <div className="text-[11px] text-slate-500">{f.detail}</div>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Bundled Related Entities */}
              {related.length > 0 && (
                <section className="bg-indigo-50/40 border border-indigo-200 rounded-lg p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-[11px] uppercase tracking-wider font-semibold text-indigo-950">
                      Bundled Related Entities ({related.length + 1} total · Combined AUM{' '}
                      {fmtUsd(bundle?.bundle_aum_usd)})
                    </div>
                    <span className="text-[11px] text-indigo-700">
                      Linked by shared EIN, CIK, or sponsor stem
                    </span>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {related.map((sib) => (
                      <button
                        key={sib.id}
                        type="button"
                        onClick={() => onSelectInstitution?.(sib.id)}
                        className="bg-white border border-indigo-200 hover:border-indigo-400 rounded-md p-2.5 text-left cursor-pointer transition-colors"
                      >
                        <div className="text-xs font-semibold text-slate-900 truncate">
                          {sib.name}
                        </div>
                        <div className="text-[11px] text-slate-500 flex items-center justify-between mt-1 tabular-nums">
                          <span>
                            {SEGMENT_LABELS[sib.segment] || sib.segment}
                            {sib.state ? ` · ${sib.state}` : ''}
                          </span>
                          <span className="font-semibold text-slate-800">
                            {fmtUsd(sib.aum_usd)}
                          </span>
                        </div>
                      </button>
                    ))}
                  </div>
                </section>
              )}

              {/* Dossier Summary */}
              {prof?.dossier_summary && (
                <div className="bg-white border border-slate-200 rounded-lg p-4 text-xs text-slate-700 leading-relaxed">
                  <div className="text-[10px] uppercase tracking-wider font-semibold text-slate-500 mb-1.5">
                    Executive Summary
                  </div>
                  {prof.dossier_summary}
                </div>
              )}

              {/* Multi-Year Trend Chart + Table */}
              {historyAsc.length > 0 && (
                <section className="bg-white border border-slate-200 rounded-lg p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-800">
                      Multi-Year Filing Trajectory ({historyAsc.length} Years)
                    </div>
                    {prof?.return_5yr_pct != null && (
                      <span className="text-[11px] font-medium text-slate-600 tabular-nums">
                        5Y Ann: <strong className="text-slate-900">{prof.return_5yr_pct.toFixed(2)}%</strong>
                      </span>
                    )}
                  </div>

                  {chartSeries.length >= 2 && (
                    <div className="h-44 w-full">
                      <ResponsiveContainer width="100%" height="100%">
                        <ComposedChart data={chartSeries} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                          <XAxis dataKey="year" tick={{ fontSize: 10, fill: '#475569' }} />
                          <YAxis yAxisId="left" tick={{ fontSize: 10, fill: '#475569' }} unit="B" />
                          <YAxis yAxisId="right" orientation="right" tick={{ fontSize: 10, fill: '#0D9488' }} unit="%" />
                          <Tooltip contentStyle={{ fontSize: 11, borderRadius: 6, border: '1px solid #CBD5E1' }} />
                          <Bar yAxisId="left" dataKey="aumB" name="AUM ($B)" fill="#CBD5E1" radius={[3, 3, 0, 0]} />
                          <Line yAxisId="right" type="monotone" dataKey="ret" name="Return / Yield (%)" stroke="#0F172A" strokeWidth={2} dot={{ r: 3 }} />
                        </ComposedChart>
                      </ResponsiveContainer>
                    </div>
                  )}

                  <div className="border border-slate-200 rounded overflow-x-auto">
                    <table className="w-full text-[11px]">
                      <thead>
                        <tr className="border-b border-slate-200 bg-slate-50 text-slate-500 text-left text-[10px] uppercase tracking-wider">
                          <th className="py-1.5 px-2.5 font-semibold">Year</th>
                          <th className="py-1.5 px-2 font-semibold text-right">AUM</th>
                          <th className="py-1.5 px-2 font-semibold text-right">Return / Yld</th>
                          <th className="py-1.5 px-2 font-semibold text-right">Funded</th>
                          <th className="py-1.5 px-2 font-semibold text-right">Fee Bps</th>
                          <th className="py-1.5 px-2.5 font-semibold">Advisor / Roster</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {historyDesc.map((h) => {
                          const ret = h.return_pct ?? h.net_inv_yield_pct
                          const advisor = h.ocio || h.consultant
                          const mgrCnt = h.managers?.length || 0
                          return (
                            <tr key={h.year}>
                              <td className="py-1.5 px-2.5 font-semibold tabular-nums text-slate-900">{h.year}</td>
                              <td className="py-1.5 px-2 text-right tabular-nums text-slate-700">{fmtUsd(h.aum_usd)}</td>
                              <td className="py-1.5 px-2 text-right tabular-nums">
                                {ret != null ? (
                                  <span className={ret < 0 ? 'text-rose-700 font-semibold' : 'text-emerald-700 font-semibold'}>
                                    {ret > 0 ? '+' : ''}
                                    {ret.toFixed(1)}%
                                  </span>
                                ) : (
                                  '—'
                                )}
                              </td>
                              <td className="py-1.5 px-2 text-right tabular-nums text-slate-600">
                                {h.funded_ratio_pct != null ? `${h.funded_ratio_pct.toFixed(1)}%` : '—'}
                              </td>
                              <td className="py-1.5 px-2 text-right tabular-nums text-slate-600">
                                {h.fee_bps != null ? `${h.fee_bps.toFixed(1)}` : '—'}
                              </td>
                              <td className="py-1.5 px-2.5 text-slate-700">
                                {advisor && <span className="font-semibold text-slate-900">{advisor}</span>}
                                {advisor && mgrCnt > 0 && ' · '}
                                {mgrCnt > 0 && <span className="text-slate-500">{mgrCnt} mgrs</span>}
                                {!advisor && mgrCnt === 0 && <span className="text-slate-400">—</span>}
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}

              {/* Competitive Insights */}
              {insights.length > 0 && (
                <section className="bg-white border border-slate-200 rounded-lg p-4">
                  <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-800 mb-2.5">
                    Competitive Triggers &amp; Peer Alerts ({insights.length})
                  </div>
                  <div className="border border-slate-200 rounded divide-y divide-slate-100">
                    {insights.map((ins) => (
                      <div key={ins.id} className="p-3 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2 mb-1">
                          <div className="flex items-center gap-1.5">
                            <span
                              className={
                                ins.severity === 'high'
                                  ? 'bg-amber-100 text-amber-900 border border-amber-300 px-1.5 py-0.5 rounded text-[9px] uppercase font-semibold'
                                  : 'bg-slate-100 text-slate-700 border border-slate-200 px-1.5 py-0.5 rounded text-[9px] uppercase font-semibold'
                              }
                            >
                              {ins.severity}
                            </span>
                            <span className="text-[10px] uppercase tracking-wider font-semibold text-slate-500">
                              {INSIGHT_CATEGORY_LABELS[ins.category] || ins.category}
                            </span>
                          </div>
                          {ins.years_analyzed && (
                            <span className="text-[10px] tabular-nums text-slate-400">
                              Filings: {ins.years_analyzed}
                            </span>
                          )}
                        </div>
                        <div className="font-semibold text-slate-900">{ins.headline}</div>
                        <div className="text-[11px] text-slate-600 mt-0.5">{ins.detail}</div>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Service Provider Matrix */}
              <section className="bg-white border border-slate-200 rounded-lg p-4">
                <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-800 mb-2.5">
                  Service Providers &amp; Incumbent Setup
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 mb-3">
                  <div className="border border-slate-200 rounded-md p-2.5 bg-slate-50/50">
                    <div className="text-[10px] uppercase tracking-wider text-slate-500">Current OCIO</div>
                    <div className="text-xs font-semibold text-slate-900 mt-0.5">
                      {prof?.current_ocio || 'None identified'}
                    </div>
                    {prof?.ocio_source && (
                      <div className="text-[10px] text-slate-500 mt-0.5">{prof.ocio_source}</div>
                    )}
                  </div>
                  <div className="border border-slate-200 rounded-md p-2.5 bg-slate-50/50">
                    <div className="text-[10px] uppercase tracking-wider text-slate-500">Investment Consultant</div>
                    <div className="text-xs font-semibold text-slate-900 mt-0.5">
                      {prof?.investment_consultant || 'None identified'}
                    </div>
                    {prof?.consultant_source && (
                      <div className="text-[10px] text-slate-500 mt-0.5">{prof.consultant_source}</div>
                    )}
                  </div>
                  <div className="border border-slate-200 rounded-md p-2.5 bg-slate-50/50">
                    <div className="text-[10px] uppercase tracking-wider text-slate-500">Custodian</div>
                    <div className="text-xs font-semibold text-slate-900 mt-0.5">
                      {prof?.custodian || '—'}
                    </div>
                  </div>
                </div>

                {managers.length > 0 && (
                  <div className="border border-slate-200 rounded overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b border-slate-200 bg-slate-50 text-left text-[10px] uppercase tracking-wider text-slate-500">
                          <th className="py-1.5 px-2.5 font-semibold">Provider / Manager</th>
                          <th className="py-1.5 px-2 font-semibold">Role</th>
                          <th className="py-1.5 px-2 font-semibold">DOL Codes</th>
                          <th className="py-1.5 px-2 font-semibold text-right">Fee</th>
                          <th className="py-1.5 px-2.5 font-semibold">Source</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {managers.map((m, i) => (
                          <tr key={`${m.name}-${i}`}>
                            <td className="py-1.5 px-2.5 font-semibold text-slate-900">
                              {m.name}
                              {m.raw_name && m.raw_name.toLowerCase() !== m.name.toLowerCase() && (
                                <div className="text-[10px] font-normal text-slate-500">{m.raw_name}</div>
                              )}
                            </td>
                            <td className="py-1.5 px-2 uppercase text-[10px]">
                              <span
                                className={
                                  m.role === 'ocio'
                                    ? 'bg-amber-100 text-amber-900 px-1.5 py-0.5 rounded font-semibold'
                                    : m.role === 'consultant'
                                      ? 'bg-slate-100 text-slate-800 border border-slate-300 px-1.5 py-0.5 rounded font-semibold'
                                      : 'text-slate-600'
                                }
                              >
                                {m.role}
                              </span>
                            </td>
                            <td className="py-1.5 px-2 tabular-nums text-[10px] text-slate-500">
                              {m.service_codes && m.service_codes.length > 0 ? m.service_codes.join(', ') : '—'}
                            </td>
                            <td className="py-1.5 px-2 text-right tabular-nums font-semibold text-slate-900">
                              {fmtUsd(m.fee_usd)}
                            </td>
                            <td className="py-1.5 px-2.5 text-[10px] text-slate-500">
                              {m.source || '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

              {/* Asset Allocation */}
              {allocEntries.length > 0 && (
                <section className="bg-white border border-slate-200 rounded-lg p-4">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[11px] uppercase tracking-wider font-semibold text-slate-800">
                      Asset Allocation ({prof?.allocation_as_of || 'Latest'})
                    </span>
                    {prof?.discount_rate_pct != null && (
                      <span className="text-[11px] text-slate-600 tabular-nums">
                        Discount / EROA: <strong className="text-slate-900">{prof.discount_rate_pct.toFixed(2)}%</strong>
                      </span>
                    )}
                  </div>
                  <div className="flex h-3.5 w-full rounded-full overflow-hidden bg-slate-100">
                    {allocEntries.map(([k, pct]) => (
                      <div
                        key={k}
                        style={{
                          width: `${Math.max(1, pct)}%`,
                          backgroundColor: ALLOC_COLORS[k] || '#64748B',
                        }}
                        title={`${k.replace(/_/g, ' ')}: ${pct.toFixed(1)}%`}
                      />
                    ))}
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-x-4 gap-y-1.5 mt-3 text-xs">
                    {allocEntries.map(([k, pct]) => (
                      <div key={k} className="flex items-center justify-between gap-2 border-b border-slate-100 py-1">
                        <span className="flex items-center gap-1.5 text-slate-600 capitalize truncate">
                          <span
                            className="inline-block w-2.5 h-2.5 rounded-xs shrink-0"
                            style={{ backgroundColor: ALLOC_COLORS[k] || '#64748B' }}
                          />
                          {k.replace(/_990/g, '').replace(/_/g, ' ')}
                        </span>
                        <span className="font-semibold text-slate-900 tabular-nums">{pct.toFixed(1)}%</span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Opportunity Score Drivers */}
              {inst.score_breakdown && inst.score_breakdown.length > 0 && (
                <section className="bg-white border border-slate-200 rounded-lg p-4">
                  <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-800 mb-2.5">
                    Opportunity Score Drivers
                  </div>
                  <div className="space-y-2">
                    {inst.score_breakdown.map((b, idx) => (
                      <div key={idx} className="flex items-center justify-between gap-3 text-xs border-b border-slate-100 pb-2 last:border-b-0 last:pb-0">
                        <div>
                          <span className="font-semibold text-slate-900">{b.factor}</span>
                          <span className="text-slate-500">{' — '}{b.detail}</span>
                        </div>
                        <span className="bg-emerald-50 text-emerald-700 border border-emerald-200 px-2 py-0.5 rounded font-semibold tabular-nums shrink-0">
                          +{b.points}
                        </span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Mandate Events */}
              {events.length > 0 && (
                <section className="bg-white border border-slate-200 rounded-lg p-4">
                  <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-800 mb-2.5">
                    Mandate &amp; Trade-Press Signals ({events.length})
                  </div>
                  <div className="divide-y divide-slate-100 border border-slate-200 rounded">
                    {events.map((ev) => (
                      <div key={ev.id} className="p-2.5 text-xs">
                        <div className="flex items-center justify-between gap-2 text-[10px] uppercase tracking-wider">
                          <span
                            className={
                              ev.event_type === 'rfp'
                                ? 'bg-amber-100 text-amber-900 border border-amber-300 px-1.5 py-0.5 rounded font-semibold'
                                : 'bg-slate-100 text-slate-700 px-1.5 py-0.5 rounded font-semibold'
                            }
                          >
                            {ev.event_type.replace('_', ' ')}
                          </span>
                          <span className="text-slate-400 tabular-nums">
                            {ev.source_publication} · {ev.published_date || 'Recent'}
                          </span>
                        </div>
                        <div className="mt-1 font-semibold text-slate-900">
                          {ev.source_url ? (
                            <a
                              href={ev.source_url}
                              target="_blank"
                              rel="noreferrer"
                              className="no-underline! text-slate-900 hover:text-sky-700 hover:underline!"
                            >
                              {ev.headline}
                            </a>
                          ) : (
                            ev.headline
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Contacts */}
              {contacts.length > 0 && (
                <section className="bg-white border border-slate-200 rounded-lg p-4">
                  <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-800 mb-2.5">
                    Key Decision-Makers ({contacts.length})
                  </div>
                  <div className="divide-y divide-slate-100 border border-slate-200 rounded text-xs">
                    {contacts.map((c) => (
                      <div key={c.id} className="px-3 py-2 flex items-center justify-between gap-3">
                        <div className="min-w-0">
                          <span className="font-semibold text-slate-900">{c.full_name}</span>
                          <span className="text-slate-500">{' · '}{c.title}</span>
                          {c.email && (
                            <div className="text-[11px] text-sky-700 truncate">{c.email}</div>
                          )}
                        </div>
                        <span className="tabular-nums text-slate-600 shrink-0">
                          {c.compensation_usd ? fmtUsd(c.compensation_usd) : c.source_name}
                        </span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Citations */}
              {citations.length > 0 && (
                <section className="bg-white border border-slate-200 rounded-lg p-4">
                  <div className="text-[11px] uppercase tracking-wider font-semibold text-slate-800 mb-2.5">
                    Primary Filings &amp; Sources ({citations.length})
                  </div>
                  <div className="divide-y divide-slate-100 border border-slate-200 rounded text-[11px]">
                    {citations.slice(0, 12).map((c, idx) => (
                      <div key={idx} className="px-3 py-2 flex items-baseline justify-between gap-3">
                        <div className="min-w-0">
                          <span className="uppercase text-[10px] font-semibold text-slate-700 mr-2">
                            {c.field}
                          </span>
                          <span className="text-slate-600 break-words">
                            {c.value || c.source}
                          </span>
                        </div>
                        {c.url && (
                          <a
                            href={c.url}
                            target="_blank"
                            rel="noreferrer"
                            className="shrink-0 text-[11px] font-medium text-sky-700 no-underline! hover:underline!"
                          >
                            Source ↗
                          </a>
                        )}
                      </div>
                    ))}
                  </div>
                </section>
              )}
            </>
          )}
        </div>
      </aside>
    </div>
  )
}
