'use client'

import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import {
  INSIGHT_CATEGORY_LABELS,
  MandyInsightsResponse,
  SEGMENT_LABELS,
  fmtUsd,
} from '@/lib/mandyApi'

interface InsightsTabProps {
  insightsData: MandyInsightsResponse | null
  insightCategory: string
  setInsightCategory: (v: string) => void
  insightSeverity: string
  setInsightSeverity: (v: string) => void
  insightSegment: string
  setInsightSegment: (v: string) => void
  onSelectInstitution: (id: string) => void
}

const SEG_KEYS = ['endowment_foundation', 'private_db', 'public_db', 'insurance'] as const

export default function InsightsTab({
  insightsData,
  insightCategory,
  setInsightCategory,
  insightSeverity,
  setInsightSeverity,
  insightSegment,
  setInsightSegment,
  onSelectInstitution,
}: InsightsTabProps) {
  const chartData = SEG_KEYS.map((segKey) => {
    const b = insightsData?.peer_benchmarks?.[segKey]
    return {
      segment: SEGMENT_LABELS[segKey],
      medianFeeBps: b?.median_fee_bps ?? 0,
      p75FeeBps: b?.p75_fee_bps ?? 0,
      medianReturn: b?.median_return_pct ?? b?.median_net_inv_yield_pct ?? 0,
    }
  })

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        {/* Peer Benchmark Table */}
        <section className="xl:col-span-7 bg-white border border-slate-200 rounded-lg shadow-2xs overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between">
            <div>
              <h2 className="text-xs font-semibold text-slate-900 uppercase tracking-wider mb-0!">
                Segment Peer Benchmarks
              </h2>
              <p className="text-[11px] text-slate-500 mt-0.5 mb-0!">
                Cross-sectional medians computed from multi-year filings
              </p>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50 text-slate-500 text-left text-[11px] font-semibold uppercase tracking-wider">
                  <th className="py-2 px-3">Segment</th>
                  <th className="py-2 px-2 text-right">Peers</th>
                  <th className="py-2 px-2 text-right">Med Fee</th>
                  <th className="py-2 px-2 text-right">P75 Fee</th>
                  <th className="py-2 px-2 text-right">Med Return/Yld</th>
                  <th className="py-2 px-2 text-right">Med Funded</th>
                  <th className="py-2 px-3 text-right">Med Alts</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {SEG_KEYS.map((segKey) => {
                  const b = insightsData?.peer_benchmarks?.[segKey]
                  return (
                    <tr key={segKey} className="hover:bg-slate-50">
                      <td className="py-2.5 px-3 font-semibold text-slate-900">
                        {SEGMENT_LABELS[segKey]}
                      </td>
                      <td className="py-2.5 px-2 text-right tabular-nums text-slate-600">
                        {b?.peer_count ?? 0}
                      </td>
                      <td className="py-2.5 px-2 text-right tabular-nums">
                        <span className="font-semibold text-slate-900">
                          {b?.median_fee_bps != null ? `${b.median_fee_bps.toFixed(1)} bps` : '—'}
                        </span>
                        {b?.fee_benchmark_source === 'reference_baseline' && (
                          <span className="text-[9px] text-slate-400 ml-1">ref</span>
                        )}
                      </td>
                      <td className="py-2.5 px-2 text-right tabular-nums text-slate-600">
                        {b?.p75_fee_bps != null ? `${b.p75_fee_bps.toFixed(1)} bps` : '—'}
                      </td>
                      <td className="py-2.5 px-2 text-right tabular-nums font-medium text-slate-900">
                        {b?.median_return_pct != null
                          ? `${b.median_return_pct.toFixed(2)}%`
                          : b?.median_net_inv_yield_pct != null
                            ? `${b.median_net_inv_yield_pct.toFixed(2)}% yld`
                            : '—'}
                      </td>
                      <td className="py-2.5 px-2 text-right tabular-nums text-slate-600">
                        {b?.median_funded_pct != null ? `${b.median_funded_pct.toFixed(1)}%` : '—'}
                      </td>
                      <td className="py-2.5 px-3 text-right tabular-nums text-slate-600">
                        {b?.median_alts_pct != null ? `${b.median_alts_pct.toFixed(1)}%` : '—'}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </section>

        {/* Fee Benchmark Comparison Chart */}
        <section className="xl:col-span-5 bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs flex flex-col">
          <div className="mb-2">
            <h2 className="text-xs font-semibold text-slate-900 uppercase tracking-wider mb-0!">
              Fee Load Distribution (bps)
            </h2>
            <p className="text-[11px] text-slate-500 mt-0.5 mb-0!">
              Median vs. 75th-percentile investment fee load by segment
            </p>
          </div>
          <div className="h-44 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chartData} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                <XAxis dataKey="segment" tick={{ fontSize: 10, fill: '#475569' }} />
                <YAxis tick={{ fontSize: 10, fill: '#475569' }} />
                <Tooltip
                  contentStyle={{
                    fontSize: 11,
                    borderRadius: 6,
                    border: '1px solid #CBD5E1',
                  }}
                />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="medianFeeBps" name="Median bps" fill="#0F172A" radius={[3, 3, 0, 0]} />
                <Bar dataKey="p75FeeBps" name="P75 bps" fill="#D97706" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </section>
      </div>

      {/* Insight Category Filter Pills */}
      <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setInsightCategory('')}
            className={`px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer ${
              insightCategory === ''
                ? 'bg-slate-900 text-white'
                : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
            }`}
          >
            All Triggers ({Object.values(insightsData?.counts_by_category || {}).reduce((a, b) => a + b, 0)})
          </button>
          {Object.entries(INSIGHT_CATEGORY_LABELS).map(([k, lbl]) => {
            const cnt = insightsData?.counts_by_category?.[k] || 0
            return (
              <button
                key={k}
                type="button"
                onClick={() => setInsightCategory(insightCategory === k ? '' : k)}
                className={`px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer tabular-nums ${
                  insightCategory === k
                    ? 'bg-slate-900 text-white'
                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                }`}
              >
                {lbl} ({cnt})
              </button>
            )
          })}
        </div>

        <div className="flex items-center gap-2">
          <select
            value={insightSeverity}
            onChange={(e) => setInsightSeverity(e.target.value)}
            className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white text-slate-800"
          >
            <option value="">All Severities</option>
            <option value="high">High Priority</option>
            <option value="medium">Medium</option>
          </select>
          <select
            value={insightSegment}
            onChange={(e) => setInsightSegment(e.target.value)}
            className="rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white text-slate-800"
          >
            <option value="">All Segments</option>
            {SEG_KEYS.map((k) => (
              <option key={k} value={k}>
                {SEGMENT_LABELS[k]}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Ranked Trigger Feed */}
      <div className="bg-white border border-slate-200 rounded-lg shadow-2xs divide-y divide-slate-100">
        {(insightsData?.items || []).map((ins) => (
          <div
            key={`${ins.institution_id}-${ins.id}`}
            onClick={() => ins.institution_id && onSelectInstitution(ins.institution_id)}
            className="p-4 hover:bg-slate-50 cursor-pointer flex flex-col md:flex-row md:items-start justify-between gap-3 transition-colors"
          >
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2 mb-1.5">
                <span
                  className={
                    ins.severity === 'high'
                      ? 'bg-amber-100 text-amber-900 border border-amber-300 px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase tracking-wide'
                      : 'bg-slate-100 text-slate-700 border border-slate-200 px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase tracking-wide'
                  }
                >
                  {ins.severity}
                </span>
                <span className="text-[11px] font-semibold text-slate-500 uppercase tracking-wide">
                  {INSIGHT_CATEGORY_LABELS[ins.category] || ins.category}
                </span>
                <span className="text-slate-300">·</span>
                <span className="font-semibold text-xs text-slate-900">
                  {ins.institution_name}
                </span>
                <span className="text-[11px] text-slate-500">
                  {SEGMENT_LABELS[ins.segment || ''] || ins.segment}
                  {ins.state ? ` · ${ins.state}` : ''}
                </span>
              </div>
              <div className="text-sm font-semibold text-slate-900">{ins.headline}</div>
              <div className="text-xs text-slate-600 mt-1 leading-relaxed">{ins.detail}</div>
            </div>

            <div className="shrink-0 flex md:flex-col items-end justify-between gap-1 text-right tabular-nums">
              <div className="text-sm font-semibold text-slate-900">{fmtUsd(ins.aum_usd)}</div>
              {ins.delta != null && (
                <span className="text-[11px] font-medium px-2 py-0.5 rounded bg-slate-100 text-slate-700">
                  Δ {ins.delta > 0 ? '+' : ''}{ins.delta}
                </span>
              )}
              {(ins.current_ocio || ins.investment_consultant) && (
                <div className="text-[11px] text-slate-500 max-w-[180px] truncate">
                  {ins.current_ocio || ins.investment_consultant}
                </div>
              )}
              {ins.years_analyzed && (
                <div className="text-[10px] text-slate-400">Filings: {ins.years_analyzed}</div>
              )}
            </div>
          </div>
        ))}
        {(!insightsData || insightsData.items.length === 0) && (
          <div className="p-8 text-center text-xs text-slate-500">
            No insights match these filters yet. Enrich additional prospects in Stage 2 to populate multi-year signals.
          </div>
        )}
      </div>
    </div>
  )
}
