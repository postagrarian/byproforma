'use client'

import {
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
} from 'recharts'
import {
  MandyCompetitor,
  SEGMENT_COLORS,
  SEGMENT_LABELS,
  fmtUsd,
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
  const filtered = competitors.filter((c) => {
    if (compSearch && !c.name.toLowerCase().includes(compSearch.toLowerCase())) return false
    if (compRole && !c.roles.includes(compRole)) return false
    return true
  })

  const active =
    filtered.find((c) => c.name === selectedComp) || filtered[0] || null

  const segBreakdown = active
    ? Object.entries(active.segments).map(([seg, count]) => ({
        name: SEGMENT_LABELS[seg] || seg,
        value: count,
        color: SEGMENT_COLORS[seg] || '#64748B',
      }))
    : []

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* Left Directory */}
      <div className="lg:col-span-5 bg-white border border-slate-200 rounded-lg shadow-2xs overflow-hidden flex flex-col">
        <div className="p-3 border-b border-slate-200 flex gap-2 bg-slate-50/70">
          <input
            type="text"
            value={compSearch}
            onChange={(e) => setCompSearch(e.target.value)}
            placeholder="Filter OCIO, consultant, manager..."
            className="flex-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs focus:border-slate-900 focus:outline-none"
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
        </div>

        <div className="divide-y divide-slate-100 max-h-[640px] overflow-y-auto">
          {filtered.map((c) => {
            const isSel = active?.name === c.name
            return (
              <button
                key={c.name}
                type="button"
                onClick={() => setSelectedComp(c.name)}
                className={`w-full text-left px-3.5 py-2.5 flex items-center justify-between gap-3 cursor-pointer transition-colors ${
                  isSel ? 'bg-slate-900 text-white' : 'hover:bg-slate-50 text-slate-900'
                }`}
              >
                <div className="min-w-0">
                  <div className="text-xs font-semibold truncate">{c.name}</div>
                  <div className={`text-[10px] uppercase tracking-wider mt-0.5 ${isSel ? 'text-slate-300' : 'text-slate-500'}`}>
                    {c.roles.join(' · ')}
                  </div>
                </div>
                <div className="text-right tabular-nums shrink-0">
                  <div className="text-xs font-semibold">
                    {c.mandate_count} mandate{c.mandate_count === 1 ? '' : 's'}
                  </div>
                  <div className={`text-[11px] ${isSel ? 'text-slate-300' : 'text-slate-500'}`}>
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
            <div className="bg-white border border-slate-200 rounded-lg p-4 shadow-2xs flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div>
                <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  {active.roles.join(' · ')}
                </div>
                <h2 className="text-lg font-semibold text-slate-900 mt-0.5 mb-2!">
                  {active.name}
                </h2>
                <div className="grid grid-cols-3 gap-4 text-xs tabular-nums">
                  <div>
                    <div className="text-[11px] text-slate-500">Mandates</div>
                    <div className="text-base font-semibold text-slate-900">{active.mandate_count}</div>
                  </div>
                  <div>
                    <div className="text-[11px] text-slate-500">Client AUM</div>
                    <div className="text-base font-semibold text-slate-900">{fmtUsd(active.total_aum_usd)}</div>
                  </div>
                  <div>
                    <div className="text-[11px] text-slate-500">Disclosed Fees</div>
                    <div className="text-base font-semibold text-slate-900">{fmtUsd(active.total_fees_usd)}</div>
                  </div>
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

            <div className="bg-white border border-slate-200 rounded-lg shadow-2xs overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 bg-slate-50 text-slate-500 text-left text-[11px] font-semibold uppercase tracking-wider">
                      <th className="py-2 px-3">Client Institution</th>
                      <th className="py-2 px-2">Segment</th>
                      <th className="py-2 px-2">Role</th>
                      <th className="py-2 px-2">DOL Codes</th>
                      <th className="py-2 px-2 text-right">Client AUM</th>
                      <th className="py-2 px-3 text-right">Fee</th>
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
                        <td className="py-2 px-2 tabular-nums text-[11px] text-slate-500">
                          {cl.service_codes && cl.service_codes.length
                            ? cl.service_codes.join(', ')
                            : '—'}
                        </td>
                        <td className="py-2 px-2 text-right tabular-nums font-semibold text-slate-900">
                          {fmtUsd(cl.aum_usd)}
                        </td>
                        <td className="py-2 px-3 text-right tabular-nums font-medium text-slate-700">
                          {cl.fee_usd ? fmtUsd(cl.fee_usd) : '—'}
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
  )
}
