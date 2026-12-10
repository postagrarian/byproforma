'use client'

import { useMemo, useState } from 'react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import {
  AUM_TIER_LABELS,
  MandyCompetitor,
  SEGMENT_COLORS,
  SEGMENT_LABELS,
  fmtUsd,
  isJpmorganFirm,
} from '@/lib/mandyApi'

interface CompetitorsTabProps {
  competitors: MandyCompetitor[]
  selectedComp: string | null
  setSelectedComp: (name: string) => void
  compSearch: string
  setCompSearch: (v: string) => void
  compRole: string
  setCompRole: (v: string) => void
  onSelectInstitution: (id: string) => void
}

type LandscapeView = 'win_loss' | 'aum_growth' | 'performance' | 'fees'
type CompSortBy = 'mandates' | 'net_wins' | 'aum' | 'aum_growth' | 'return_5y' | 'fee_bps'
type ServiceFilter = 'all' | 'ocio' | 'consultant' | 'manager'

const JPM_COLOR = '#D97706'
const JPM_COLOR_LIGHT = '#F59E0B'
const SEGMENT_KEYS = ['endowment_foundation', 'public_db', 'private_db', 'insurance'] as const
const AUM_TIER_KEYS = ['250_500', '500_1000', '1000_2500', '2500_5000'] as const

function fmtPct(v?: number | null): string {
  if (v == null || Number.isNaN(v)) return '—'
  return `${v >= 0 ? '+' : ''}${v.toFixed(1)}%`
}

function fmtBps(v?: number | null): string {
  if (v == null || Number.isNaN(v)) return '—'
  return `${v.toFixed(1)} bps`
}

function shortFirmLabel(name: string, isJpm: boolean): string {
  const clean = name
    .replace(' Asset Management', ' AM')
    .replace(' Investment Management', ' IM')
    .replace(' (Willis Towers Watson)', '')
    .replace(' (Graystone)', '')
  const trimmed = clean.length > 20 ? `${clean.slice(0, 18)}…` : clean
  return isJpm ? `★ ${trimmed}` : trimmed
}

function ensureJpmIncluded(
  topList: MandyCompetitor[],
  allPool: MandyCompetitor[],
  limit = 10
): MandyCompetitor[] {
  const sliced = topList.slice(0, limit)
  const names = new Set(sliced.map((c) => c.name))
  const jpmExtras = allPool.filter((c) => isJpmorganFirm(c) && !names.has(c.name))
  return [...sliced, ...jpmExtras.slice(0, 2)]
}

export default function CompetitorsTab({
  competitors,
  selectedComp,
  setSelectedComp,
  compSearch,
  setCompSearch,
  compRole,
  setCompRole,
  onSelectInstitution,
}: CompetitorsTabProps) {
  const [landscapeView, setLandscapeView] = useState<LandscapeView>('win_loss')
  const [wlService, setWlService] = useState<ServiceFilter>('all')
  const [compSort, setCompSort] = useState<CompSortBy>('mandates')

  const jpmFirms = useMemo(
    () => competitors.filter((c) => isJpmorganFirm(c)),
    [competitors]
  )

  const filtered = useMemo(() => {
    const base = competitors.filter((c) => {
      if (compSearch && !c.name.toLowerCase().includes(compSearch.toLowerCase())) return false
      if (compRole && !c.roles.includes(compRole)) return false
      return true
    })
    return [...base].sort((a, b) => {
      if (compSort === 'net_wins') return (b.net_wins ?? 0) - (a.net_wins ?? 0) || b.mandate_count - a.mandate_count
      if (compSort === 'aum') return b.total_aum_usd - a.total_aum_usd
      if (compSort === 'aum_growth') return (b.avg_aum_cagr_pct ?? -999) - (a.avg_aum_cagr_pct ?? -999)
      if (compSort === 'return_5y') return (b.avg_return_5yr_pct ?? -999) - (a.avg_return_5yr_pct ?? -999)
      if (compSort === 'fee_bps') return (b.avg_fee_bps ?? -1) - (a.avg_fee_bps ?? -1)
      return b.mandate_count - a.mandate_count || b.total_aum_usd - a.total_aum_usd
    })
  }, [competitors, compSearch, compRole, compSort])

  const active =
    filtered.find((c) => c.name === selectedComp) || filtered[0] || null

  const segBreakdown = active
    ? Object.entries(active.segments).map(([seg, count]) => ({
        name: SEGMENT_LABELS[seg] || seg,
        value: count,
        color: SEGMENT_COLORS[seg] || '#64748B',
      }))
    : []

  // Landscape chart datasets (always include J.P. Morgan if present)
  const winLossChartData = useMemo(() => {
    const withWl = competitors
      .map((c) => {
        const wins =
          wlService === 'all'
            ? c.total_wins ?? 0
            : c.wins_by_role?.[wlService] ?? 0
        const losses =
          wlService === 'all'
            ? c.total_losses ?? 0
            : c.losses_by_role?.[wlService] ?? 0
        return { comp: c, wins, losses, activity: wins + losses }
      })
      .filter((x) => x.activity > 0 || isJpmorganFirm(x.comp))
      .sort((a, b) => b.activity - a.activity || b.comp.mandate_count - a.comp.mandate_count)

    const chosen = ensureJpmIncluded(
      withWl.map((x) => x.comp),
      competitors,
      10
    )
    const map = new Map(withWl.map((x) => [x.comp.name, x]))
    return chosen.map((c) => {
      const item = map.get(c.name)
      const isJpm = isJpmorganFirm(c)
      return {
        fullName: c.name,
        label: shortFirmLabel(c.name, isJpm),
        isJpm,
        wins: item?.wins ?? 0,
        losses: -(item?.losses ?? 0),
        lossesAbs: item?.losses ?? 0,
      }
    })
  }, [competitors, wlService])

  const aumGrowthChartData = useMemo(() => {
    const pool = competitors
      .filter((c) => c.avg_aum_cagr_pct != null || c.avg_aum_growth_1yr_pct != null)
      .sort((a, b) => (b.avg_aum_cagr_pct ?? b.avg_aum_growth_1yr_pct ?? -999) - (a.avg_aum_cagr_pct ?? a.avg_aum_growth_1yr_pct ?? -999))
    const chosen = ensureJpmIncluded(pool, competitors, 10)
    return chosen
      .filter((c) => c.avg_aum_cagr_pct != null || c.avg_aum_growth_1yr_pct != null)
      .map((c) => {
        const isJpm = isJpmorganFirm(c)
        return {
          fullName: c.name,
          label: shortFirmLabel(c.name, isJpm),
          isJpm,
          cagr: c.avg_aum_cagr_pct ?? c.avg_aum_growth_1yr_pct ?? 0,
          growth1y: c.avg_aum_growth_1yr_pct,
        }
      })
  }, [competitors])

  const perfChartData = useMemo(() => {
    const pool = competitors
      .filter((c) => c.avg_return_5yr_pct != null || c.avg_return_1yr_pct != null)
      .sort((a, b) => (b.avg_return_5yr_pct ?? b.avg_return_1yr_pct ?? -999) - (a.avg_return_5yr_pct ?? a.avg_return_1yr_pct ?? -999))
    const chosen = ensureJpmIncluded(pool, competitors, 10)
    return chosen
      .filter((c) => c.avg_return_5yr_pct != null || c.avg_return_1yr_pct != null)
      .map((c) => {
        const isJpm = isJpmorganFirm(c)
        return {
          fullName: c.name,
          label: shortFirmLabel(c.name, isJpm),
          isJpm,
          ret5y: c.avg_return_5yr_pct ?? c.avg_return_1yr_pct ?? 0,
          ret1y: c.avg_return_1yr_pct,
        }
      })
  }, [competitors])

  const feeChartData = useMemo(() => {
    const pool = competitors
      .filter((c) => c.avg_fee_bps != null)
      .sort((a, b) => b.mandate_count - a.mandate_count)
    const chosen = ensureJpmIncluded(pool, competitors, 10)
    return chosen
      .filter((c) => c.avg_fee_bps != null)
      .map((c) => {
        const isJpm = isJpmorganFirm(c)
        return {
          fullName: c.name,
          label: shortFirmLabel(c.name, isJpm),
          isJpm,
          avgFeeBps: c.avg_fee_bps ?? 0,
          sampleN: c.fee_sample_n ?? 0,
        }
      })
  }, [competitors])

  const feeMatrixRows = useMemo(() => {
    const pool = competitors.filter((c) => c.avg_fee_bps != null)
    return ensureJpmIncluded(pool, competitors, 8)
  }, [competitors])

  const activeIsJpm = isJpmorganFirm(active)

  const handleBarClick = (d: unknown) => {
    const item = d as { payload?: { fullName?: string }; fullName?: string } | null
    const fn = item?.payload?.fullName ?? item?.fullName
    if (fn) setSelectedComp(fn)
  }

  return (
    <div className="space-y-4">
      {/* J.P. Morgan Spotlight Banner */}
      {jpmFirms.length > 0 && (
        <div className="bg-amber-50/90 border border-amber-300 rounded-lg px-4 py-3 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider bg-amber-500 text-white shrink-0 mt-0.5">
              JPM Focus
            </span>
            <div>
              <div className="text-xs font-semibold text-amber-950">
                J.P. Morgan Highlighted Across Competitor Landscape
              </div>
              <div className="text-[11px] text-amber-800 mt-0.5">
                {jpmFirms.length} matched J.P. Morgan entity{jpmFirms.length === 1 ? '' : 's'} ·{' '}
                {jpmFirms.reduce((s, c) => s + c.mandate_count, 0)} total mandates ·{' '}
                {fmtUsd(jpmFirms.reduce((s, c) => s + c.total_aum_usd, 0))} client AUM ·{' '}
                Net Wins: +{jpmFirms.reduce((s, c) => s + (c.total_wins ?? 0), 0)} / -
                {jpmFirms.reduce((s, c) => s + (c.total_losses ?? 0), 0)}
              </div>
            </div>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {jpmFirms.map((jf) => (
              <button
                key={jf.name}
                type="button"
                onClick={() => setSelectedComp(jf.name)}
                className={`px-2.5 py-1 rounded text-[11px] font-medium cursor-pointer transition-colors ${
                  active?.name === jf.name
                    ? 'bg-amber-600 text-white'
                    : 'bg-white border border-amber-300 text-amber-900 hover:bg-amber-100'
                }`}
              >
                {jf.name} ({jf.mandate_count})
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Landscape Comparison Panel */}
      <section className="bg-white border border-slate-200 rounded-lg shadow-2xs p-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-3">
          <div>
            <h2 className="text-xs font-semibold text-slate-900 uppercase tracking-wider mb-0!">
              Competitor Landscape Analytics
            </h2>
            <p className="text-[11px] text-slate-500 mt-0.5 mb-0!">
              Wins/losses by service type, client AUM growth, investment returns, and fee benchmarks ·{' '}
              <span className="text-amber-700 font-semibold">Amber bars = J.P. Morgan</span>
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                ['win_loss', 'Wins & Losses'],
                ['aum_growth', 'AUM Growth'],
                ['performance', 'Performance'],
                ['fees', 'Fees by Segment & AUM'],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                onClick={() => setLandscapeView(k)}
                className={`px-2.5 py-1 rounded text-xs font-medium cursor-pointer transition-colors ${
                  landscapeView === k
                    ? 'bg-slate-900 text-white'
                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>
        </div>

        {landscapeView === 'win_loss' && (
          <div>
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-1.5 text-[11px]">
                <span className="text-slate-500 font-medium">Service Type:</span>
                {(['all', 'ocio', 'consultant', 'manager'] as const).map((svc) => (
                  <button
                    key={svc}
                    type="button"
                    onClick={() => setWlService(svc)}
                    className={`px-2 py-0.5 rounded uppercase text-[10px] font-semibold cursor-pointer ${
                      wlService === svc
                        ? 'bg-slate-800 text-white'
                        : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                    }`}
                  >
                    {svc}
                  </button>
                ))}
              </div>
              <div className="text-[11px] text-slate-500">
                Derived from multi-year filing switches &amp; trade-press hires/terminations
              </div>
            </div>
            <div className="h-56">
              {winLossChartData.length > 0 ? (
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={winLossChartData} margin={{ top: 8, right: 16, left: 0, bottom: 24 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                    <XAxis dataKey="label" tick={{ fontSize: 10 }} interval={0} angle={-15} textAnchor="end" />
                    <YAxis tick={{ fontSize: 10 }} allowDecimals={false} />
                    <ReferenceLine y={0} stroke="#64748B" />
                    <Tooltip
                      contentStyle={{ fontSize: 11, borderRadius: 6 }}
                      formatter={(val, name) => [
                        typeof val === 'number' ? Math.abs(val) : String(val ?? ''),
                        name === 'wins' ? 'Wins' : 'Losses',
                      ]}
                    />
                    <Bar dataKey="wins" name="wins" radius={[3, 3, 0, 0]} onClick={handleBarClick}>
                      {winLossChartData.map((entry) => (
                        <Cell
                          key={`w-${entry.fullName}`}
                          fill={entry.isJpm ? JPM_COLOR : '#10B981'}
                          className="cursor-pointer"
                        />
                      ))}
                    </Bar>
                    <Bar dataKey="losses" name="losses" radius={[0, 0, 3, 3]} onClick={handleBarClick}>
                      {winLossChartData.map((entry) => (
                        <Cell
                          key={`l-${entry.fullName}`}
                          fill={entry.isJpm ? JPM_COLOR_LIGHT : '#F43F5E'}
                          className="cursor-pointer"
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                <div className="h-full flex items-center justify-center text-xs text-slate-500">
                  No win/loss switches recorded yet. Run multi-year enrichment or market sweep to populate.
                </div>
              )}
            </div>
          </div>
        )}

        {landscapeView === 'aum_growth' && (
          <div className="h-56">
            {aumGrowthChartData.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={aumGrowthChartData} margin={{ top: 8, right: 16, left: 0, bottom: 24 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                  <XAxis dataKey="label" tick={{ fontSize: 10 }} interval={0} angle={-15} textAnchor="end" />
                  <YAxis tick={{ fontSize: 10 }} unit="%" />
                  <ReferenceLine y={0} stroke="#64748B" />
                  <Tooltip
                    contentStyle={{ fontSize: 11, borderRadius: 6 }}
                    formatter={(val) => [
                      typeof val === 'number' ? `${val.toFixed(2)}%` : String(val ?? ''),
                      'Client AUM CAGR',
                    ]}
                  />
                  <Bar dataKey="cagr" radius={[3, 3, 0, 0]} onClick={handleBarClick}>
                    {aumGrowthChartData.map((entry) => (
                      <Cell
                        key={entry.fullName}
                        fill={entry.isJpm ? JPM_COLOR : '#334155'}
                        className="cursor-pointer"
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-xs text-slate-500">
                No multi-year AUM growth history available yet.
              </div>
            )}
          </div>
        )}

        {landscapeView === 'performance' && (
          <div className="h-56">
            {perfChartData.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={perfChartData} margin={{ top: 8, right: 16, left: 0, bottom: 24 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                  <XAxis dataKey="label" tick={{ fontSize: 10 }} interval={0} angle={-15} textAnchor="end" />
                  <YAxis tick={{ fontSize: 10 }} unit="%" />
                  <ReferenceLine y={0} stroke="#64748B" />
                  <Tooltip
                    contentStyle={{ fontSize: 11, borderRadius: 6 }}
                    formatter={(val) => [
                      typeof val === 'number' ? `${val.toFixed(2)}%` : String(val ?? ''),
                      'Avg 5Y Ann. Return',
                    ]}
                  />
                  <Bar dataKey="ret5y" radius={[3, 3, 0, 0]} onClick={handleBarClick}>
                    {perfChartData.map((entry) => (
                      <Cell
                        key={entry.fullName}
                        fill={entry.isJpm ? JPM_COLOR : '#2563EB'}
                        className="cursor-pointer"
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center text-xs text-slate-500">
                No client investment return history available yet.
              </div>
            )}
          </div>
        )}

        {landscapeView === 'fees' && (
          <div className="space-y-4">
            <div className="h-52">
              {feeChartData.length > 0 ? (
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={feeChartData} margin={{ top: 8, right: 16, left: 0, bottom: 24 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                    <XAxis dataKey="label" tick={{ fontSize: 10 }} interval={0} angle={-15} textAnchor="end" />
                    <YAxis tick={{ fontSize: 10 }} unit=" bps" />
                    <Tooltip
                      contentStyle={{ fontSize: 11, borderRadius: 6 }}
                      formatter={(val) => [
                        typeof val === 'number' ? `${val.toFixed(1)} bps` : String(val ?? ''),
                        'Avg Fee',
                      ]}
                    />
                    <Bar dataKey="avgFeeBps" radius={[3, 3, 0, 0]} onClick={handleBarClick}>
                      {feeChartData.map((entry) => (
                        <Cell
                          key={entry.fullName}
                          fill={entry.isJpm ? JPM_COLOR : '#0D9488'}
                          className="cursor-pointer"
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                <div className="h-full flex items-center justify-center text-xs text-slate-500">
                  No fee disclosures available yet.
                </div>
              )}
            </div>

            {/* Fee Matrix across Client Types & AUM Tiers */}
            {feeMatrixRows.length > 0 && (
              <div className="overflow-x-auto border border-slate-200 rounded-md">
                <table className="w-full text-[11px]">
                  <thead>
                    <tr className="bg-slate-50 border-b border-slate-200 text-slate-500 uppercase tracking-wider text-[10px]">
                      <th className="py-2 px-3 text-left">Provider</th>
                      <th className="py-2 px-2 text-right">Overall</th>
                      {SEGMENT_KEYS.map((s) => (
                        <th key={s} className="py-2 px-2 text-right">
                          {SEGMENT_LABELS[s]}
                        </th>
                      ))}
                      {AUM_TIER_KEYS.map((t) => (
                        <th key={t} className="py-2 px-2 text-right">
                          {AUM_TIER_LABELS[t]}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 tabular-nums">
                    {feeMatrixRows.map((c) => {
                      const isJpm = isJpmorganFirm(c)
                      return (
                        <tr
                          key={c.name}
                          onClick={() => setSelectedComp(c.name)}
                          className={`cursor-pointer ${
                            isJpm
                              ? 'bg-amber-50/90 hover:bg-amber-100/80 font-semibold text-amber-950'
                              : 'hover:bg-slate-50 text-slate-700'
                          }`}
                        >
                          <td className="py-1.5 px-3 font-semibold whitespace-nowrap">
                            {isJpm && (
                              <span className="inline-block px-1 py-0.2 mr-1.5 rounded text-[9px] bg-amber-500 text-white uppercase">
                                JPM
                              </span>
                            )}
                            {c.name}
                          </td>
                          <td className="py-1.5 px-2 text-right font-semibold">{fmtBps(c.avg_fee_bps)}</td>
                          {SEGMENT_KEYS.map((s) => (
                            <td key={s} className="py-1.5 px-2 text-right">
                              {fmtBps(c.fees_by_segment?.[s]?.avg_fee_bps)}
                            </td>
                          ))}
                          {AUM_TIER_KEYS.map((t) => (
                            <td key={t} className="py-1.5 px-2 text-right">
                              {fmtBps(c.fees_by_aum_tier?.[t]?.avg_fee_bps)}
                            </td>
                          ))}
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Directory + Detail Split */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Left Directory */}
        <div className="lg:col-span-5 bg-white border border-slate-200 rounded-lg shadow-2xs overflow-hidden flex flex-col">
          <div className="p-3 border-b border-slate-200 flex flex-wrap gap-2 bg-slate-50/70">
            <input
              type="text"
              value={compSearch}
              onChange={(e) => setCompSearch(e.target.value)}
              placeholder="Filter OCIO, consultant, manager..."
              className="flex-1 min-w-[140px] rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs focus:border-slate-900 focus:outline-none"
            />
            <select
              value={compRole}
              onChange={(e) => setCompRole(e.target.value)}
              className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-xs"
            >
              <option value="">All Roles</option>
              <option value="ocio">OCIO</option>
              <option value="consultant">Consultant</option>
              <option value="manager">Manager</option>
              <option value="custodian">Custodian</option>
            </select>
            <select
              value={compSort}
              onChange={(e) => setCompSort(e.target.value as CompSortBy)}
              className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-xs"
            >
              <option value="mandates">Sort: Mandates</option>
              <option value="net_wins">Sort: Net Wins</option>
              <option value="aum">Sort: Client AUM</option>
              <option value="aum_growth">Sort: AUM Growth</option>
              <option value="return_5y">Sort: 5Y Return</option>
              <option value="fee_bps">Sort: Avg Fee</option>
            </select>
          </div>

          <div className="divide-y divide-slate-100 max-h-[680px] overflow-y-auto">
            {filtered.map((c) => {
              const isSel = active?.name === c.name
              const isJpm = isJpmorganFirm(c)
              const wins = c.total_wins ?? 0
              const losses = c.total_losses ?? 0
              return (
                <button
                  key={c.name}
                  type="button"
                  onClick={() => setSelectedComp(c.name)}
                  className={`w-full text-left px-3.5 py-2.5 flex items-center justify-between gap-3 cursor-pointer transition-colors ${
                    isJpm ? 'border-l-4 border-l-amber-500' : ''
                  } ${
                    isSel
                      ? isJpm
                        ? 'bg-amber-600 text-white'
                        : 'bg-slate-900 text-white'
                      : isJpm
                      ? 'bg-amber-50/70 hover:bg-amber-100/80 text-slate-900'
                      : 'hover:bg-slate-50 text-slate-900'
                  }`}
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      {isJpm && (
                        <span
                          className={`px-1 py-0.2 rounded text-[9px] font-bold uppercase shrink-0 ${
                            isSel ? 'bg-white text-amber-700' : 'bg-amber-500 text-white'
                          }`}
                        >
                          JPM
                        </span>
                      )}
                      <span className="text-xs font-semibold truncate">{c.name}</span>
                    </div>
                    <div
                      className={`text-[10px] uppercase tracking-wider mt-0.5 ${
                        isSel ? 'text-white/80' : 'text-slate-500'
                      }`}
                    >
                      {c.roles.join(' · ')}
                      {(wins > 0 || losses > 0) && (
                        <span className="ml-2 normal-case font-semibold">
                          +{wins} / -{losses} W/L
                        </span>
                      )}
                      {c.avg_fee_bps != null && (
                        <span className="ml-2 normal-case">{fmtBps(c.avg_fee_bps)}</span>
                      )}
                    </div>
                  </div>
                  <div className="text-right tabular-nums shrink-0">
                    <div className="text-xs font-semibold">
                      {c.mandate_count} mandate{c.mandate_count === 1 ? '' : 's'}
                    </div>
                    <div className={`text-[11px] ${isSel ? 'text-white/80' : 'text-slate-500'}`}>
                      {fmtUsd(c.total_aum_usd)}
                    </div>
                  </div>
                </button>
              )
            })}
            {filtered.length === 0 && (
              <div className="p-8 text-center text-xs text-slate-500">
                No providers matched. Run Stage 2 enrichment to index providers.
              </div>
            )}
          </div>
        </div>

        {/* Right Mandate Breakdown */}
        <div className="lg:col-span-7">
          {active ? (
            <div className="space-y-4">
              {/* Header & KPIs */}
              <div
                className={`bg-white border rounded-lg p-4 shadow-2xs flex flex-col sm:flex-row sm:items-center justify-between gap-4 ${
                  activeIsJpm ? 'border-amber-400 ring-1 ring-amber-200' : 'border-slate-200'
                }`}
              >
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    {activeIsJpm && (
                      <span className="px-1.5 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider bg-amber-500 text-white">
                        J.P. Morgan Focus
                      </span>
                    )}
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                      {active.roles.join(' · ')}
                    </span>
                  </div>
                  <h2 className="text-lg font-semibold text-slate-900 mt-0.5 mb-2!">
                    {active.name}
                  </h2>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-x-4 gap-y-2 text-xs tabular-nums">
                    <div>
                      <div className="text-[11px] text-slate-500">Mandates / AUM</div>
                      <div className="text-sm font-semibold text-slate-900">
                        {active.mandate_count} · {fmtUsd(active.total_aum_usd)}
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] text-slate-500">Wins / Losses</div>
                      <div className="text-sm font-semibold text-slate-900">
                        <span className="text-emerald-700">+{active.total_wins ?? 0}</span>
                        {' / '}
                        <span className="text-rose-600">-{active.total_losses ?? 0}</span>
                        <span className="text-[11px] font-normal text-slate-500 ml-1">
                          (Net {(active.net_wins ?? 0) >= 0 ? '+' : ''}
                          {active.net_wins ?? 0})
                        </span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] text-slate-500">Avg Fee</div>
                      <div className="text-sm font-semibold text-slate-900">
                        {fmtBps(active.avg_fee_bps)}
                        {active.total_fees_usd > 0 && (
                          <span className="text-[11px] font-normal text-slate-500 ml-1">
                            ({fmtUsd(active.total_fees_usd)})
                          </span>
                        )}
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] text-slate-500">Client AUM Growth</div>
                      <div className="text-sm font-semibold text-slate-900">
                        {fmtPct(active.avg_aum_cagr_pct)}
                        <span className="text-[11px] font-normal text-slate-500 ml-1">
                          CAGR (1Y {fmtPct(active.avg_aum_growth_1yr_pct)})
                        </span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[11px] text-slate-500">Client Performance</div>
                      <div className="text-sm font-semibold text-slate-900">
                        {fmtPct(active.avg_return_5yr_pct)}
                        <span className="text-[11px] font-normal text-slate-500 ml-1">
                          5Y (1Y {fmtPct(active.avg_return_1yr_pct)})
                        </span>
                      </div>
                    </div>
                    {active.avg_net_inv_yield_pct != null && (
                      <div>
                        <div className="text-[11px] text-slate-500">Insurance Net Yield</div>
                        <div className="text-sm font-semibold text-slate-900">
                          {fmtPct(active.avg_net_inv_yield_pct)}
                        </div>
                      </div>
                    )}
                  </div>
                </div>

                {segBreakdown.length > 0 && (
                  <div className="w-36 h-28 shrink-0">
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie
                          data={segBreakdown}
                          dataKey="value"
                          nameKey="name"
                          innerRadius={24}
                          outerRadius={44}
                          paddingAngle={2}
                        >
                          {segBreakdown.map((entry) => (
                            <Cell key={entry.name} fill={entry.color} />
                          ))}
                        </Pie>
                        <Tooltip contentStyle={{ fontSize: 11, borderRadius: 6 }} />
                      </PieChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </div>

              {/* Wins & Losses by Service Type + Fee Breakdown */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs">
                  <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 mb-2!">
                    Wins &amp; Losses by Service Type
                  </h3>
                  <div className="grid grid-cols-3 gap-2 text-center tabular-nums mb-3">
                    {(['ocio', 'consultant', 'manager'] as const).map((svc) => {
                      const w = active.wins_by_role?.[svc] ?? 0
                      const l = active.losses_by_role?.[svc] ?? 0
                      return (
                        <div key={svc} className="bg-slate-50 rounded p-2 border border-slate-100">
                          <div className="text-[10px] uppercase font-semibold text-slate-500">{svc}</div>
                          <div className="text-xs font-semibold mt-0.5">
                            <span className="text-emerald-700">+{w}</span>
                            {' / '}
                            <span className="text-rose-600">-{l}</span>
                          </div>
                        </div>
                      )
                    })}
                  </div>
                  {active.win_loss_events && active.win_loss_events.length > 0 ? (
                    <div className="space-y-1.5 max-h-36 overflow-y-auto text-[11px]">
                      {active.win_loss_events.slice(0, 8).map((ev, idx) => (
                        <div
                          key={`${ev.date}-${idx}`}
                          className="flex items-start justify-between gap-2 border-t border-slate-100 pt-1.5"
                        >
                          <div className="min-w-0">
                            <span
                              className={`inline-block px-1 py-0.2 rounded text-[9px] font-bold uppercase mr-1.5 ${
                                ev.outcome === 'win'
                                  ? 'bg-emerald-100 text-emerald-800'
                                  : 'bg-rose-100 text-rose-800'
                              }`}
                            >
                              {ev.outcome} · {ev.service_type}
                            </span>
                            {ev.institution_id ? (
                              <button
                                type="button"
                                onClick={() => onSelectInstitution(ev.institution_id!)}
                                className="font-medium text-slate-900 hover:underline cursor-pointer text-left"
                              >
                                {ev.institution_name || ev.institution_id}
                              </button>
                            ) : (
                              <span className="font-medium text-slate-800">
                                {ev.institution_name || ev.headline || 'Mandate event'}
                              </span>
                            )}
                            {ev.counterparty && (
                              <span className="text-slate-500 ml-1">
                                ({ev.outcome === 'win' ? 'from' : 'to'} {ev.counterparty})
                              </span>
                            )}
                          </div>
                          <span className="text-[10px] text-slate-400 shrink-0 tabular-nums">
                            {ev.date} · {ev.source}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="text-[11px] text-slate-400">No switches or hire/termination events recorded.</div>
                  )}
                </div>

                <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs">
                  <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 mb-2!">
                    Average Fees by Client Type &amp; AUM
                  </h3>
                  <div className="grid grid-cols-2 gap-3 text-[11px] tabular-nums">
                    <div>
                      <div className="text-[10px] font-semibold uppercase text-slate-400 mb-1">By Segment</div>
                      <div className="space-y-1">
                        {SEGMENT_KEYS.map((seg) => {
                          const b = active.fees_by_segment?.[seg]
                          if (!b) return null
                          return (
                            <div key={seg} className="flex justify-between">
                              <span className="text-slate-600 truncate mr-2">{SEGMENT_LABELS[seg]}</span>
                              <span className="font-semibold text-slate-900">{fmtBps(b.avg_fee_bps)}</span>
                            </div>
                          )
                        })}
                        {Object.keys(active.fees_by_segment || {}).length === 0 && (
                          <div className="text-slate-400">—</div>
                        )}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] font-semibold uppercase text-slate-400 mb-1">By AUM Tier</div>
                      <div className="space-y-1">
                        {Object.entries(active.fees_by_aum_tier || {}).map(([tier, b]) => (
                          <div key={tier} className="flex justify-between">
                            <span className="text-slate-600 truncate mr-2">
                              {AUM_TIER_LABELS[tier] || tier}
                            </span>
                            <span className="font-semibold text-slate-900">{fmtBps(b.avg_fee_bps)}</span>
                          </div>
                        ))}
                        {Object.keys(active.fees_by_aum_tier || {}).length === 0 && (
                          <div className="text-slate-400">—</div>
                        )}
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              {/* Client Mandates Table */}
              <div className="bg-white border border-slate-200 rounded-lg shadow-2xs overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 bg-slate-50 text-slate-500 text-left text-[11px] font-semibold uppercase tracking-wider">
                        <th className="py-2 px-3">Client Institution</th>
                        <th className="py-2 px-2">Segment</th>
                        <th className="py-2 px-2">Role</th>
                        <th className="py-2 px-2 text-right">Client AUM</th>
                        <th className="py-2 px-2 text-right">AUM CAGR</th>
                        <th className="py-2 px-2 text-right">5Y Ret</th>
                        <th className="py-2 px-3 text-right">Fee ($ / bps)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {active.clients.map((cl) => (
                        <tr
                          key={cl.id}
                          onClick={() => onSelectInstitution(cl.id)}
                          className="hover:bg-slate-50 cursor-pointer"
                        >
                          <td className="py-2 px-3 font-semibold text-slate-900">
                            {cl.name}
                            {cl.state && (
                              <span className="text-[11px] font-normal text-slate-500 ml-1">
                                ({cl.state})
                              </span>
                            )}
                          </td>
                          <td className="py-2 px-2 text-[11px] text-slate-600">
                            {SEGMENT_LABELS[cl.segment] || cl.segment}
                          </td>
                          <td className="py-2 px-2 uppercase text-[10px] font-semibold text-slate-700">
                            {cl.role}
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums font-semibold text-slate-900">
                            {fmtUsd(cl.aum_usd)}
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums text-[11px] text-slate-700">
                            {fmtPct(cl.aum_cagr_pct ?? cl.aum_growth_1yr_pct)}
                          </td>
                          <td className="py-2 px-2 text-right tabular-nums text-[11px] text-slate-700">
                            {fmtPct(cl.return_5yr_pct ?? cl.return_1yr_pct)}
                          </td>
                          <td className="py-2 px-3 text-right tabular-nums font-medium text-slate-700">
                            {cl.fee_usd ? fmtUsd(cl.fee_usd) : '—'}
                            {cl.effective_fee_bps != null && (
                              <span className="text-[10px] text-slate-500 ml-1">
                                ({cl.effective_fee_bps.toFixed(1)}b)
                              </span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          ) : (
            <div className="bg-white border border-slate-200 rounded-lg p-8 text-center text-xs text-slate-500">
              Select a provider on the left to inspect matched mandates.
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
