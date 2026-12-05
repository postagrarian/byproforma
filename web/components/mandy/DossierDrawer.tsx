'use client'

import { useEffect, useState } from 'react'
import {
  ALLOC_COLORS,
  MandyDossier,
  SEGMENT_LABELS,
  fmtSubSegment,
  fmtUsd,
  getInstitutionDossier,
  triggerEnrich,
} from '@/lib/mandyApi'
import { PALETTE } from '@/lib/palette'

interface DossierDrawerProps {
  institutionId: string | null
  onClose: () => void
  onEnrichTriggered?: () => void
}

export default function DossierDrawer({
  institutionId,
  onClose,
  onEnrichTriggered,
}: DossierDrawerProps) {
  const [dossier, setDossier] = useState<MandyDossier | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [enriching, setEnriching] = useState(false)

  useEffect(() => {
    if (!institutionId) {
      setDossier(null)
      return
    }
    let cancelled = false
    setLoading(true)
    setError(null)
    getInstitutionDossier(institutionId)
      .then((d) => {
        if (!cancelled) setDossier(d)
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : 'Failed to load dossier')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [institutionId])

  useEffect(() => {
    if (!institutionId) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [institutionId, onClose])

  if (!institutionId) return null

  const handleEnrich = async () => {
    setEnriching(true)
    try {
      await triggerEnrich({ institution_ids: [institutionId] })
      onEnrichTriggered?.()
    } finally {
      window.setTimeout(() => setEnriching(false), 1200)
    }
  }

  const inst = dossier?.institution
  const prof = dossier?.profile
  const allocEntries = Object.entries(prof?.asset_allocation || {}).sort((a, b) => b[1] - a[1])
  const managers = prof?.incumbent_managers || []
  const citations = prof?.citations || []
  const events = dossier?.events || []
  const contacts = dossier?.contacts || []

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/30" onClick={onClose}>
      <aside
        className="w-full max-w-2xl bg-white border-l border-black h-full overflow-y-auto flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Sticky Drawer Header */}
        <div className="sticky top-0 z-10 bg-white border-b border-black px-5 py-3 flex items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="text-[10px] uppercase tracking-[0.14em] font-light text-black/60">
              {inst ? `${SEGMENT_LABELS[inst.segment] || inst.segment} · ${fmtSubSegment(inst.sub_segment)}` : 'COMPETITIVE DOSSIER'}
            </div>
            <h2 className="text-base font-bold leading-snug mb-0! mt-0.5 truncate">
              {inst?.name || 'Loading...'}
            </h2>
            {inst && (
              <div className="text-[11px] font-light text-black/70 mt-0.5 flex flex-wrap gap-x-3 gap-y-0.5">
                <span>{[inst.city, inst.state].filter(Boolean).join(', ') || 'US'}</span>
                {inst.ein && <span className="tabular-nums">EIN {inst.ein}</span>}
                {inst.cik && <span className="tabular-nums">CIK {inst.cik}</span>}
                {inst.dol_plan_num && <span className="tabular-nums">PN {inst.dol_plan_num}</span>}
                {inst.website && (
                  <a href={inst.website} target="_blank" rel="noreferrer">
                    Website
                  </a>
                )}
              </div>
            )}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleEnrich}
              disabled={enriching}
              className="btn-industrial px-2.5 py-1 text-[10px] uppercase tracking-[0.12em] font-bold bg-white text-black"
            >
              {enriching ? 'Queued...' : 'Re-Enrich'}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="btn-industrial px-2.5 py-1 text-[10px] uppercase tracking-[0.12em] font-bold bg-black text-white"
            >
              Close
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="p-5 space-y-5 flex-1">
          {loading && <div className="text-xs font-light">Loading competitive dossier...</div>}
          {error && <div className="text-xs font-bold text-brand-orange">{error}</div>}

          {inst && (
            <>
              {/* Key Metrics Row */}
              <div className="grid grid-cols-2 sm:grid-cols-4 border border-black divide-y sm:divide-y-0 sm:divide-x divide-black">
                <div className="p-3">
                  <div className="text-[9px] uppercase tracking-[0.14em] text-black/60">AUM ({inst.aum_as_of_year || 'Latest'})</div>
                  <div className="text-lg font-bold tabular-nums mt-0.5">{fmtUsd(inst.aum_usd)}</div>
                </div>
                <div className="p-3">
                  <div className="text-[9px] uppercase tracking-[0.14em] text-black/60">Opportunity Score</div>
                  <div className="mt-0.5 flex items-center gap-2">
                    <span
                      className={`text-lg font-bold tabular-nums ${
                        inst.opportunity_score >= 55 ? 'chip-gain px-1.5 inline-block' : ''
                      }`}
                    >
                      {inst.opportunity_score.toFixed(0)}/100
                    </span>
                  </div>
                </div>
                <div className="p-3">
                  <div className="text-[9px] uppercase tracking-[0.14em] text-black/60">
                    {prof?.funded_ratio_pct != null
                      ? 'Funded Ratio'
                      : prof?.net_inv_yield_pct != null
                        ? 'Net Inv Yield'
                        : 'Spending Rate'}
                  </div>
                  <div className="text-lg font-bold tabular-nums mt-0.5">
                    {prof?.funded_ratio_pct != null
                      ? `${prof.funded_ratio_pct.toFixed(1)}%`
                      : prof?.net_inv_yield_pct != null
                        ? `${prof.net_inv_yield_pct.toFixed(2)}%`
                        : prof?.spending_rate_pct != null
                          ? `${prof.spending_rate_pct.toFixed(2)}%`
                          : '—'}
                  </div>
                </div>
                <div className="p-3">
                  <div className="text-[9px] uppercase tracking-[0.14em] text-black/60">Disclosed Fees</div>
                  <div className="text-lg font-bold tabular-nums mt-0.5">
                    {prof?.estimated_fee_bps != null
                      ? `${prof.estimated_fee_bps.toFixed(1)} bps`
                      : prof?.total_fees_usd
                        ? fmtUsd(prof.total_fees_usd)
                        : '—'}
                  </div>
                  {prof?.total_fees_usd ? (
                    <div className="text-[10px] font-light text-black/60 tabular-nums">
                      {fmtUsd(prof.total_fees_usd)}/yr
                    </div>
                  ) : null}
                </div>
              </div>

              {/* Dossier Summary */}
              {prof?.dossier_summary && (
                <blockquote className="text-xs font-light leading-relaxed">
                  {prof.dossier_summary}
                </blockquote>
              )}

              {/* Service Provider Matrix */}
              <section>
                <div className="text-[10px] uppercase tracking-[0.14em] font-bold mb-2">
                  Service Providers & Incumbent Setup
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 border border-black divide-y sm:divide-y-0 sm:divide-x divide-black mb-3">
                  <div className="p-2.5">
                    <div className="text-[9px] uppercase tracking-[0.12em] text-black/60">Current OCIO</div>
                    <div className="text-xs font-bold mt-0.5">{prof?.current_ocio || 'None identified'}</div>
                    {prof?.ocio_source && (
                      <div className="text-[10px] font-light text-black/60 mt-0.5">{prof.ocio_source}</div>
                    )}
                  </div>
                  <div className="p-2.5">
                    <div className="text-[9px] uppercase tracking-[0.12em] text-black/60">Investment Consultant</div>
                    <div className="text-xs font-bold mt-0.5">{prof?.investment_consultant || 'None identified'}</div>
                    {prof?.consultant_source && (
                      <div className="text-[10px] font-light text-black/60 mt-0.5">{prof.consultant_source}</div>
                    )}
                  </div>
                  <div className="p-2.5">
                    <div className="text-[9px] uppercase tracking-[0.12em] text-black/60">Custodian</div>
                    <div className="text-xs font-bold mt-0.5">{prof?.custodian || '—'}</div>
                  </div>
                </div>

                {managers.length > 0 && (
                  <div className="border border-black overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b border-black bg-black/5 text-left text-[9px] uppercase tracking-[0.12em]">
                          <th className="py-1.5 px-2 font-bold">Provider / Manager</th>
                          <th className="py-1.5 px-2 font-bold">Role</th>
                          <th className="py-1.5 px-2 font-bold">DOL Codes</th>
                          <th className="py-1.5 px-2 font-bold text-right">Fee</th>
                          <th className="py-1.5 px-2 font-bold">Source</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-black/15">
                        {managers.map((m, i) => (
                          <tr key={`${m.name}-${i}`}>
                            <td className="py-1.5 px-2 font-bold">
                              {m.name}
                              {m.raw_name && m.raw_name.toLowerCase() !== m.name.toLowerCase() && (
                                <div className="text-[10px] font-light text-black/60">{m.raw_name}</div>
                              )}
                            </td>
                            <td className="py-1.5 px-2 uppercase text-[10px] tracking-[0.08em]">
                              <span
                                className={
                                  m.role === 'ocio'
                                    ? 'bg-brand-orange text-black px-1 font-bold'
                                    : m.role === 'consultant'
                                      ? 'border border-black px-1 font-bold'
                                      : 'font-light'
                                }
                              >
                                {m.role}
                              </span>
                            </td>
                            <td className="py-1.5 px-2 tabular-nums text-[10px] font-light">
                              {m.service_codes && m.service_codes.length > 0 ? m.service_codes.join(', ') : '—'}
                            </td>
                            <td className="py-1.5 px-2 text-right tabular-nums font-bold">
                              {fmtUsd(m.fee_usd)}
                            </td>
                            <td className="py-1.5 px-2 text-[10px] font-light text-black/70">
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
                <section>
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[10px] uppercase tracking-[0.14em] font-bold">
                      Asset Allocation ({prof?.allocation_as_of || 'Latest'})
                    </span>
                    {prof?.discount_rate_pct != null && (
                      <span className="text-[10px] font-light tabular-nums">
                        Discount / EROA: <strong className="font-bold">{prof.discount_rate_pct.toFixed(2)}%</strong>
                      </span>
                    )}
                  </div>
                  <div className="flex h-4 w-full border border-black overflow-hidden">
                    {allocEntries.map(([k, pct]) => (
                      <div
                        key={k}
                        style={{
                          width: `${Math.max(1, pct)}%`,
                          backgroundColor: ALLOC_COLORS[k] || PALETTE.slate,
                        }}
                        title={`${k.replace(/_/g, ' ')}: ${pct.toFixed(1)}%`}
                      />
                    ))}
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-x-4 gap-y-1 mt-2 text-xs">
                    {allocEntries.map(([k, pct]) => (
                      <div key={k} className="flex items-center justify-between gap-2 border-b border-dashed border-black/20 py-0.5">
                        <span className="flex items-center gap-1.5 font-light capitalize truncate">
                          <span
                            className="inline-block w-2 h-2 border border-black/40 shrink-0"
                            style={{ backgroundColor: ALLOC_COLORS[k] || PALETTE.slate }}
                          />
                          {k.replace(/_990/g, '').replace(/_/g, ' ')}
                        </span>
                        <span className="font-bold tabular-nums">{pct.toFixed(1)}%</span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Opportunity Score Breakdown */}
              {inst.score_breakdown && inst.score_breakdown.length > 0 && (
                <section>
                  <div className="text-[10px] uppercase tracking-[0.14em] font-bold mb-2">
                    Opportunity Score Drivers
                  </div>
                  <div className="border border-black divide-y divide-black/15">
                    {inst.score_breakdown.map((b, idx) => (
                      <div key={idx} className="px-3 py-1.5 flex items-baseline justify-between gap-3 text-xs">
                        <div>
                          <span className="font-bold">{b.factor}</span>
                          <span className="font-light text-black/70">{' — '}{b.detail}</span>
                        </div>
                        <span className="chip-gain px-1.5 font-bold tabular-nums shrink-0">+{b.points}</span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Mandate Events */}
              {events.length > 0 && (
                <section>
                  <div className="text-[10px] uppercase tracking-[0.14em] font-bold mb-2">
                    Mandate & Trade-Press Signals ({events.length})
                  </div>
                  <div className="border border-black divide-y divide-black/15">
                    {events.map((ev) => (
                      <div key={ev.id} className="p-2.5 text-xs">
                        <div className="flex items-center justify-between gap-2 text-[10px] uppercase tracking-[0.1em]">
                          <span
                            className={
                              ev.event_type === 'rfp'
                                ? 'bg-brand-orange text-black px-1 font-bold'
                                : 'border border-black px-1 font-bold'
                            }
                          >
                            {ev.event_type.replace('_', ' ')}
                          </span>
                          <span className="font-light text-black/60 tabular-nums">
                            {ev.source_publication} · {ev.published_date || 'Recent'}
                          </span>
                        </div>
                        <div className="mt-1 font-bold">
                          {ev.source_url ? (
                            <a href={ev.source_url} target="_blank" rel="noreferrer">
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

              {/* Key Contacts (when disclosed in filings) */}
              {contacts.length > 0 && (
                <section>
                  <div className="text-[10px] uppercase tracking-[0.14em] font-bold mb-2">
                    Filing Officers ({contacts.length})
                  </div>
                  <div className="border border-black divide-y divide-black/15 text-xs">
                    {contacts.map((c) => (
                      <div key={c.id} className="px-3 py-1.5 flex items-center justify-between gap-3">
                        <div>
                          <span className="font-bold">{c.full_name}</span>
                          <span className="font-light text-black/70">{' · '}{c.title}</span>
                        </div>
                        <span className="tabular-nums font-light text-black/70">
                          {c.compensation_usd ? fmtUsd(c.compensation_usd) : c.source_name}
                        </span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Primary Source Citations */}
              {citations.length > 0 && (
                <section>
                  <div className="text-[10px] uppercase tracking-[0.14em] font-bold mb-2">
                    Primary Filings & Discovered PDFs ({citations.length})
                  </div>
                  <div className="border border-black divide-y divide-black/15 text-[11px]">
                    {citations.slice(0, 12).map((c, idx) => (
                      <div key={idx} className="px-3 py-1.5 flex items-baseline justify-between gap-3">
                        <div className="min-w-0">
                          <span className="uppercase text-[9px] tracking-[0.1em] font-bold mr-2">
                            {c.field}
                          </span>
                          <span className="font-light text-black/80 break-words">
                            {c.value || c.source}
                          </span>
                        </div>
                        {c.url && (
                          <a href={c.url} target="_blank" rel="noreferrer" className="shrink-0 text-[10px]">
                            Source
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
