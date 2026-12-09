'use client'

import {
  MandyAgentRun,
  MandyEvent,
  fmtDuration,
  fmtUsd,
  triggerEnrich,
  triggerMarketSweep,
  triggerScouts,
} from '@/lib/mandyApi'

interface SignalsTabProps {
  events: MandyEvent[]
  runs: MandyAgentRun[]
  activeJobs: string[]
  eventTypeFilter: string
  setEventTypeFilter: (v: string) => void
  enrichSegment: string
  setEnrichSegment: (v: string) => void
  enrichLimit: number
  setEnrichLimit: (n: number) => void
  runAction: (label: string, fn: () => Promise<unknown>) => void
  onSelectInstitution: (id: string) => void
}

const EVENT_FILTERS = [
  { k: '', l: 'All Signals' },
  { k: 'rfp', l: 'RFP' },
  { k: 'ocio_hire', l: 'OCIO Hire' },
  { k: 'consultant_hire', l: 'Consultant' },
  { k: 'termination', l: 'Termination' },
  { k: 'cio_change', l: 'CIO Move' },
]

export default function SignalsTab({
  events,
  runs,
  activeJobs,
  eventTypeFilter,
  setEventTypeFilter,
  enrichSegment,
  setEnrichSegment,
  enrichLimit,
  setEnrichLimit,
  runAction,
  onSelectInstitution,
}: SignalsTabProps) {
  return (
    <div className="space-y-5">
      {/* Pipeline Control Panel */}
      <section className="bg-white border border-slate-200 rounded-lg p-4 shadow-2xs">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div>
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-900 mb-0!">
              Multi-Agent Pipeline Orchestration
            </h2>
            <p className="text-xs text-slate-500 mt-0.5 mb-0!">
              Dispatch Stage 1 Scouts, Stage 2 Parallel Enrichment (Filings + Web + Synthesis), or Trade-Press Sweeps
            </p>
          </div>
          {activeJobs.length > 0 && (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-800 text-[11px] font-medium">
              <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
              Active: {activeJobs.join(', ')}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={() => runAction('Stage 1 Universe Scouts', () => triggerScouts())}
            className="px-3 py-1.5 rounded-md border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-800 cursor-pointer"
          >
            Run Stage 1 Scouts
          </button>
          <button
            type="button"
            onClick={() => runAction('Trade-Press Headline Sweep', () => triggerMarketSweep())}
            className="px-3 py-1.5 rounded-md border border-slate-300 bg-white hover:bg-slate-50 text-xs font-medium text-slate-800 cursor-pointer"
          >
            Run Trade-Press Sweep
          </button>

          <div className="flex items-center gap-2 rounded-md border border-slate-300 bg-slate-50/60 px-2.5 py-1">
            <select
              value={enrichSegment}
              onChange={(e) => setEnrichSegment(e.target.value)}
              className="text-xs bg-transparent text-slate-800 outline-none"
            >
              <option value="">All Segments</option>
              <option value="endowment_foundation">E&amp;F / Hospitals</option>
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
              className="w-14 border-l border-slate-300 pl-2 text-xs tabular-nums bg-transparent outline-none"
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
              className="px-3 py-1 rounded bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold cursor-pointer"
            >
              Enrich Batch
            </button>
          </div>
        </div>
      </section>

      {/* Trade-Press Signal Feed */}
      <section className="bg-white border border-slate-200 rounded-lg shadow-2xs overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-900 mb-0!">
            Trade-Press &amp; RFP Signal Feed ({events.length})
          </h2>
          <div className="flex flex-wrap gap-1.5">
            {EVENT_FILTERS.map((f) => (
              <button
                key={f.k || 'all'}
                type="button"
                onClick={() => setEventTypeFilter(f.k)}
                className={`px-2.5 py-1 rounded-md text-[11px] font-medium cursor-pointer ${
                  eventTypeFilter === f.k
                    ? 'bg-slate-900 text-white'
                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                }`}
              >
                {f.l}
              </button>
            ))}
          </div>
        </div>

        <div className="divide-y divide-slate-100">
          {events.map((ev) => (
            <div
              key={ev.id}
              className="p-3.5 flex flex-col sm:flex-row sm:items-start justify-between gap-3 text-xs hover:bg-slate-50/70"
            >
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2 mb-1">
                  <span
                    className={
                      ev.event_type === 'rfp'
                        ? 'bg-amber-100 text-amber-900 border border-amber-300 px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase'
                        : ev.event_type === 'ocio_hire'
                          ? 'bg-emerald-50 text-emerald-800 border border-emerald-200 px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase'
                          : 'bg-slate-100 text-slate-700 border border-slate-200 px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase'
                    }
                  >
                    {ev.event_type.replace('_', ' ')}
                  </span>
                  <span className="text-[11px] text-slate-500">
                    {ev.source_publication || 'News'}
                  </span>
                  {ev.mandate_size_usd && (
                    <span className="text-[11px] font-semibold text-slate-800 bg-slate-100 px-1.5 py-0.5 rounded tabular-nums">
                      {fmtUsd(ev.mandate_size_usd)}
                    </span>
                  )}
                  {ev.institution_id && (
                    <button
                      type="button"
                      onClick={() => onSelectInstitution(ev.institution_id || '')}
                      className="text-[11px] font-semibold text-sky-700 hover:underline cursor-pointer"
                    >
                      {ev.institution_name}
                    </button>
                  )}
                  {ev.entities_mentioned && ev.entities_mentioned.length > 0 && (
                    <span className="text-[11px] text-slate-500">
                      [{ev.entities_mentioned.join(', ')}]
                    </span>
                  )}
                </div>
                <div className="font-semibold text-slate-900">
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
              <div className="text-[11px] tabular-nums text-slate-400 shrink-0">
                {ev.published_date || '—'}
              </div>
            </div>
          ))}
          {events.length === 0 && (
            <div className="p-6 text-xs text-slate-500 text-center">
              No mandate events found for this filter.
            </div>
          )}
        </div>
      </section>

      {/* Agent Run History */}
      <section className="bg-white border border-slate-200 rounded-lg shadow-2xs overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-200">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-900 mb-0!">
            Agent Execution Log
          </h2>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50 text-slate-500 text-left text-[11px] font-semibold uppercase tracking-wider">
                <th className="py-2 px-3">Agent</th>
                <th className="py-2 px-2">Stage</th>
                <th className="py-2 px-2">Status</th>
                <th className="py-2 px-2 text-right">Processed</th>
                <th className="py-2 px-2 text-right">Upserted</th>
                <th className="py-2 px-2 text-right">Duration</th>
                <th className="py-2 px-2">Started</th>
                <th className="py-2 px-3">Diagnostics</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {runs.map((r) => (
                <tr key={r.id} className="hover:bg-slate-50/70">
                  <td className="py-2 px-3 font-semibold text-slate-900">{r.agent_name}</td>
                  <td className="py-2 px-2 uppercase text-[10px] text-slate-600">{r.stage}</td>
                  <td className="py-2 px-2">
                    <span
                      className={
                        r.status === 'completed'
                          ? 'bg-emerald-50 text-emerald-700 border border-emerald-200 px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase'
                          : r.status === 'running'
                            ? 'bg-amber-50 text-amber-800 border border-amber-200 px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase'
                            : 'bg-rose-50 text-rose-700 border border-rose-200 px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase'
                      }
                    >
                      {r.status}
                    </span>
                  </td>
                  <td className="py-2 px-2 text-right tabular-nums text-slate-700">
                    {r.items_processed.toLocaleString()}
                  </td>
                  <td className="py-2 px-2 text-right tabular-nums font-semibold text-slate-900">
                    {r.items_upserted.toLocaleString()}
                  </td>
                  <td className="py-2 px-2 text-right tabular-nums text-slate-500">
                    {fmtDuration(r.started_at, r.finished_at)}
                  </td>
                  <td className="py-2 px-2 text-[11px] tabular-nums text-slate-500">
                    {r.started_at ? r.started_at.slice(0, 19).replace('T', ' ') : '—'}
                  </td>
                  <td className="py-2 px-3 text-[11px] text-amber-800 max-w-[260px] truncate" title={r.error_message || ''}>
                    {r.error_message || <span className="text-slate-300">—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
