'use client'

import { useMemo, useState } from 'react'
import {
  ALLOC_COLORS,
  MandyFidelity,
  MandyInstitution,
  MandySummary,
  SEGMENT_COLORS,
  SEGMENT_LABELS,
  fmtSubSegment,
  fmtUsd,
  getExportCsvUrl,
} from '@/lib/mandyApi'

export type ProspectSortBy = 'aum_desc' | 'aum_asc' | 'score_desc' | 'fidelity_desc' | 'name_asc'

interface ProspectsTabProps {
  summary: MandySummary | null
  institutions: MandyInstitution[]
  totalInst: number
  loadingList: boolean
  limit: number
  offset: number
  setOffset: (offset: number) => void
  segment: string
  setSegment: (v: string) => void
  stateFilter: string
  setStateFilter: (v: string) => void
  searchQ: string
  setSearchQ: (v: string) => void
  enrichmentStatus: string
  setEnrichmentStatus: (v: string) => void
  aumBand: string
  setAumBand: (v: string) => void
  rfpOnly: boolean
  setRfpOnly: (v: boolean) => void
  bundleRelated: boolean
  setBundleRelated: (v: boolean) => void
  sortBy: ProspectSortBy
  setSortBy: (v: ProspectSortBy) => void
  onSelectInstitution: (id: string) => void
  onEnrichSelected: (ids: string[]) => void
  exportParams: Record<string, string | number | boolean | undefined>
}

const SEGMENTS = [
  { key: '', label: 'All Segments' },
  { key: 'endowment_foundation', label: 'E&F / Hospitals' },
  { key: 'private_db', label: 'Private DB' },
  { key: 'public_db', label: 'Public DB' },
  { key: 'insurance', label: 'Insurance' },
]

const AUM_BANDS = [
  { key: '', label: 'All AUM ($250M–$5B)' },
  { key: '250_500', label: '$250M – $500M' },
  { key: '500_1000', label: '$500M – $1.0B' },
  { key: '1000_2500', label: '$1.0B – $2.5B' },
  { key: '2500_5000', label: '$2.5B – $5.0B' },
]

function ScoreBadge({ score }: { score: number }) {
  if (!score || score <= 0) {
    return <span className="text-slate-400 text-xs">—</span>
  }
  const tier =
    score >= 65
      ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
      : score >= 45
        ? 'bg-sky-50 text-sky-700 border-sky-200'
        : 'bg-slate-100 text-slate-700 border-slate-200'
  return (
    <div className="inline-flex items-center gap-1.5">
      <div className="w-8 h-1.5 bg-slate-100 rounded-full overflow-hidden hidden 2xl:block">
        <div
          className={`h-full rounded-full ${
            score >= 65 ? 'bg-emerald-500' : score >= 45 ? 'bg-sky-500' : 'bg-slate-400'
          }`}
          style={{ width: `${Math.min(100, score)}%` }}
        />
      </div>
      <span className={`px-2 py-0.5 rounded text-[11px] font-semibold tabular-nums border ${tier}`}>
        {score.toFixed(0)}
      </span>
    </div>
  )
}

function FidelityBadge({ fidelity }: { fidelity?: MandyFidelity | null }) {
  if (!fidelity) return <span className="text-slate-400 text-xs">—</span>
  const cls =
    fidelity.grade === 'High'
      ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
      : fidelity.grade === 'Moderate'
        ? 'bg-sky-50 text-sky-700 border-sky-200'
        : 'bg-slate-100 text-slate-600 border-slate-200'
  return (
    <span
      title={fidelity.summary}
      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-semibold tabular-nums border ${cls}`}
    >
      <span>{fidelity.score.toFixed(0)}</span>
      <span className="text-[9px] uppercase font-medium opacity-80">{fidelity.grade}</span>
    </span>
  )
}

export default function ProspectsTab({
  summary,
  institutions,
  totalInst,
  loadingList,
  limit,
  offset,
  setOffset,
  segment,
  setSegment,
  stateFilter,
  setStateFilter,
  searchQ,
  setSearchQ,
  enrichmentStatus,
  setEnrichmentStatus,
  aumBand,
  setAumBand,
  rfpOnly,
  setRfpOnly,
  bundleRelated,
  setBundleRelated,
  sortBy,
  setSortBy,
  onSelectInstitution,
  onEnrichSelected,
  exportParams,
}: ProspectsTabProps) {
  const [selectedIds, setSelectedIds] = useState<string[]>([])

  const visibleIds = useMemo(() => institutions.map((i) => i.id), [institutions])
  const allVisibleSelected =
    visibleIds.length > 0 && visibleIds.every((id) => selectedIds.includes(id))

  const toggleAllVisible = () => {
    if (allVisibleSelected) {
      setSelectedIds((prev) => prev.filter((id) => !visibleIds.includes(id)))
    } else {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...visibleIds])))
    }
  }

  const toggleOne = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    )
  }

  const coveragePct =
    summary && summary.total_institutions > 0
      ? ((summary.enriched_count / summary.total_institutions) * 100).toFixed(1)
      : '0.0'

  const clearFilters = () => {
    setSegment('')
    setStateFilter('')
    setSearchQ('')
    setEnrichmentStatus('')
    setAumBand('')
    setRfpOnly(false)
    setOffset(0)
  }

  const hasActiveFilters = Boolean(
    segment || stateFilter || searchQ || enrichmentStatus || aumBand || rfpOnly
  )

  return (
    <div className="space-y-4">
      {/* Executive KPI Cards */}
      <div className="grid grid-cols-2 xl:grid-cols-4 gap-3">
        <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs">
          <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">
            Tracked Universe
          </div>
          <div className="mt-1 flex items-baseline justify-between">
            <span className="text-2xl font-semibold text-slate-900 tabular-nums">
              {summary ? summary.total_institutions.toLocaleString() : '—'}
            </span>
            <span className="text-[11px] text-slate-500 tabular-nums">
              {summary?.multi_entity_groups
                ? `${summary.multi_entity_groups.toLocaleString()} bundled groups`
                : 'US $250M–$5B'}
            </span>
          </div>
        </div>

        <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs">
          <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">
            Combined Assets
          </div>
          <div className="mt-1 flex items-baseline justify-between">
            <span className="text-2xl font-semibold text-slate-900 tabular-nums">
              {fmtUsd(summary?.total_aum_usd)}
            </span>
            <span className="text-[11px] text-slate-500">Verified filings</span>
          </div>
        </div>

        <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs">
          <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">
            Deep Enriched Coverage
          </div>
          <div className="mt-1 flex items-baseline justify-between">
            <span className="text-2xl font-semibold text-slate-900 tabular-nums">
              {summary ? summary.enriched_count.toLocaleString() : '—'}
            </span>
            <span className="text-[11px] font-medium text-emerald-700 bg-emerald-50 border border-emerald-200 px-1.5 py-0.5 rounded tabular-nums">
              {coveragePct}%
            </span>
          </div>
        </div>

        <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs">
          <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">
            Mandate Signals &amp; RFPs
          </div>
          <div className="mt-1 flex items-baseline justify-between">
            <span className="text-2xl font-semibold text-slate-900 tabular-nums">
              {summary ? summary.total_events.toLocaleString() : '—'}
            </span>
            {(summary?.active_rfp_count || 0) > 0 ? (
              <span className="text-[11px] font-semibold bg-amber-50 text-amber-800 border border-amber-200 px-2 py-0.5 rounded tabular-nums">
                {summary?.active_rfp_count} Active RFP
              </span>
            ) : (
              <span className="text-[11px] text-slate-500">Trade press + web</span>
            )}
          </div>
        </div>
      </div>

      {/* Segment Mix Bar */}
      {summary && summary.total_institutions > 0 && (
        <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
            <span className="text-xs font-semibold text-slate-700">
              Universe Composition by Institutional Segment
            </span>
            <div className="flex flex-wrap gap-3 text-xs">
              {Object.entries(summary.by_segment).map(([seg, st]) => (
                <button
                  key={seg}
                  type="button"
                  onClick={() => {
                    setSegment(segment === seg ? '' : seg)
                    setOffset(0)
                  }}
                  className="inline-flex items-center gap-1.5 text-slate-600 hover:text-slate-900 cursor-pointer tabular-nums"
                >
                  <span
                    className="w-2.5 h-2.5 rounded-xs shrink-0"
                    style={{ backgroundColor: SEGMENT_COLORS[seg] || '#64748B' }}
                  />
                  <span className="font-medium text-slate-800">{SEGMENT_LABELS[seg] || seg}:</span>
                  <span>{st.count.toLocaleString()}</span>
                  <span className="text-slate-400">({fmtUsd(st.total_aum_usd)})</span>
                </button>
              ))}
            </div>
          </div>
          <div className="flex h-2 w-full rounded-full overflow-hidden bg-slate-100">
            {Object.entries(summary.by_segment).map(([seg, st]) => (
              <div
                key={seg}
                style={{
                  width: `${(st.count / summary.total_institutions) * 100}%`,
                  backgroundColor: SEGMENT_COLORS[seg] || '#64748B',
                }}
                title={`${SEGMENT_LABELS[seg] || seg}: ${st.count.toLocaleString()}`}
              />
            ))}
          </div>
        </div>
      )}

      {/* Screener Toolbar */}
      <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {SEGMENTS.map((s) => {
              const active = segment === s.key
              return (
                <button
                  key={s.key || 'all'}
                  type="button"
                  onClick={() => {
                    setSegment(s.key)
                    setOffset(0)
                  }}
                  className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                    active
                      ? 'bg-slate-900 text-white'
                      : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                  }`}
                >
                  {s.label}
                </button>
              )
            })}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <label
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border text-xs font-medium cursor-pointer select-none ${
                bundleRelated
                  ? 'bg-indigo-50 border-indigo-300 text-indigo-900'
                  : 'bg-white border-slate-300 text-slate-700 hover:bg-slate-50'
              }`}
              title="Group sibling plans, foundations, and insurers sharing an EIN, CIK, or sponsor stem"
            >
              <input
                type="checkbox"
                checked={bundleRelated}
                onChange={(e) => {
                  setBundleRelated(e.target.checked)
                  setOffset(0)
                }}
                className="rounded border-slate-300"
              />
              <span>Bundle Related Entities</span>
            </label>
            {hasActiveFilters && (
              <button
                type="button"
                onClick={clearFilters}
                className="text-xs font-medium text-slate-500 hover:text-slate-900 px-2 py-1 cursor-pointer"
              >
                Reset
              </button>
            )}
            <a
              href={getExportCsvUrl({ ...exportParams, bundle_related: bundleRelated })}
              className="no-underline! inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Export CSV
            </a>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-12 gap-2 items-center">
          <input
            type="text"
            value={searchQ}
            onChange={(e) => setSearchQ(e.target.value)}
            placeholder="Search institution, OCIO, consultant, custodian, or manager..."
            className="sm:col-span-4 rounded-md border border-slate-300 px-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
          />
          <select
            value={aumBand}
            onChange={(e) => {
              setAumBand(e.target.value)
              setOffset(0)
            }}
            className="sm:col-span-2 rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white text-slate-800"
          >
            {AUM_BANDS.map((b) => (
              <option key={b.key || 'all'} value={b.key}>
                {b.label}
              </option>
            ))}
          </select>
          <select
            value={enrichmentStatus}
            onChange={(e) => {
              setEnrichmentStatus(e.target.value)
              setOffset(0)
            }}
            className="sm:col-span-2 rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white text-slate-800"
          >
            <option value="">All Statuses</option>
            <option value="enriched">Deep Enriched</option>
            <option value="filing_extracted">Filing Extracted</option>
            <option value="discovered">Discovered Only</option>
          </select>
          <input
            type="text"
            value={stateFilter}
            onChange={(e) => {
              setStateFilter(e.target.value)
              setOffset(0)
            }}
            placeholder="State (e.g. MA)"
            maxLength={2}
            className="sm:col-span-1 rounded-md border border-slate-300 px-2.5 py-1.5 text-xs uppercase text-slate-900"
          />
          <select
            value={sortBy}
            onChange={(e) => {
              setSortBy(e.target.value as ProspectSortBy)
              setOffset(0)
            }}
            className="sm:col-span-2 rounded-md border border-slate-300 px-2.5 py-1.5 text-xs bg-white text-slate-800"
          >
            <option value="score_desc">Sort: Opportunity Score</option>
            <option value="fidelity_desc">Sort: Data Fidelity</option>
            <option value="aum_desc">Sort: AUM (High → Low)</option>
            <option value="aum_asc">Sort: AUM (Low → High)</option>
            <option value="name_asc">Sort: Name (A → Z)</option>
          </select>
          <label className="sm:col-span-1 flex items-center gap-1.5 text-xs text-slate-700 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={rfpOnly}
              onChange={(e) => {
                setRfpOnly(e.target.checked)
                setOffset(0)
              }}
              className="rounded border-slate-300"
            />
            <span className="font-medium">RFP</span>
          </label>
        </div>

        {/* Bulk Action Bar */}
        {selectedIds.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-slate-900 text-white px-3 py-2 text-xs">
            <span className="font-medium tabular-nums">
              {selectedIds.length} institution{selectedIds.length === 1 ? '' : 's'} selected
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  onEnrichSelected(selectedIds)
                  setSelectedIds([])
                }}
                className="px-3 py-1 rounded bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold cursor-pointer"
              >
                Deep Enrich Selected
              </button>
              <button
                type="button"
                onClick={() => setSelectedIds([])}
                className="px-2 py-1 text-slate-300 hover:text-white cursor-pointer"
              >
                Clear
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Institutional Screener Table */}
      <div className="bg-white border border-slate-200 rounded-lg shadow-2xs overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50 text-slate-500 text-left text-[11px] font-semibold uppercase tracking-wider">
                <th className="py-2.5 pl-3 pr-1 w-8">
                  <input
                    type="checkbox"
                    checked={allVisibleSelected}
                    onChange={toggleAllVisible}
                    aria-label="Select all visible prospects"
                    className="rounded border-slate-300 cursor-pointer"
                  />
                </th>
                <th className="py-2.5 px-2.5">Institution</th>
                <th className="py-2.5 px-2">Segment</th>
                <th className="py-2.5 px-2 text-right">
                  {bundleRelated ? 'Bundle AUM' : 'AUM'}
                </th>
                <th className="py-2.5 px-2 text-right">Opp Score</th>
                <th className="py-2.5 px-2 text-right">Fidelity</th>
                <th className="py-2.5 px-2">OCIO / Consultant</th>
                <th className="py-2.5 px-2">Allocation Mix</th>
                <th className="py-2.5 px-3 text-right">Metrics</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loadingList && (
                <tr>
                  <td colSpan={9} className="py-10 text-center text-xs text-slate-500">
                    Loading institutional prospects...
                  </td>
                </tr>
              )}
              {!loadingList && institutions.length === 0 && (
                <tr>
                  <td colSpan={9} className="py-10 text-center text-xs text-slate-500">
                    No institutions match the active filters.{' '}
                    {hasActiveFilters && (
                      <button
                        type="button"
                        onClick={clearFilters}
                        className="text-slate-900 font-semibold underline cursor-pointer ml-1"
                      >
                        Reset filters
                      </button>
                    )}
                  </td>
                </tr>
              )}
              {!loadingList &&
                institutions.map((inst) => {
                  const p = inst.profile
                  const alloc = Object.entries(p?.asset_allocation || {}).sort((a, b) => b[1] - a[1])
                  const isChecked = selectedIds.includes(inst.id)
                  const bnd = inst.bundle
                  const children = inst.bundle_children || []
                  return (
                    <tr
                      key={inst.id}
                      onClick={() => onSelectInstitution(inst.id)}
                      className={`hover:bg-slate-50/90 cursor-pointer align-top transition-colors ${
                        isChecked ? 'bg-sky-50/40' : ''
                      }`}
                    >
                      <td
                        className="py-2.5 pl-3 pr-1"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <input
                          type="checkbox"
                          checked={isChecked}
                          onChange={() => toggleOne(inst.id)}
                          aria-label={`Select ${inst.name}`}
                          className="rounded border-slate-300 cursor-pointer mt-0.5"
                        />
                      </td>
                      <td className="py-2.5 px-2.5 max-w-[280px]">
                        <div className="font-semibold text-slate-900 leading-snug">
                          {inst.name}
                        </div>
                        <div className="text-[11px] text-slate-500 flex flex-wrap items-center gap-1.5 mt-0.5">
                          <span>{[inst.city, inst.state].filter(Boolean).join(', ') || 'US'}</span>
                          {bnd && bnd.bundle_count > 1 && (
                            <span
                              className="bg-indigo-50 text-indigo-800 border border-indigo-200 px-1.5 py-0.5 rounded font-semibold text-[9px] uppercase tracking-wide"
                              title={`Bundled group (${fmtUsd(bnd.bundle_aum_usd)} combined AUM)`}
                            >
                              +{bnd.bundle_count - 1} linked
                            </span>
                          )}
                          {p?.active_rfp && (
                            <span className="bg-amber-100 text-amber-900 border border-amber-300 px-1.5 py-0.5 rounded font-semibold uppercase text-[9px] tracking-wide">
                              RFP
                            </span>
                          )}
                        </div>
                        {bundleRelated && children.length > 0 && (
                          <div
                            className="mt-1.5 flex flex-wrap gap-1"
                            onClick={(e) => e.stopPropagation()}
                          >
                            {children.slice(0, 3).map((ch) => (
                              <button
                                key={ch.id}
                                type="button"
                                onClick={() => onSelectInstitution(ch.id)}
                                className="text-[10px] px-1.5 py-0.5 rounded bg-slate-100 hover:bg-slate-200 text-slate-700 truncate max-w-[220px] cursor-pointer"
                                title={`${ch.name} (${fmtUsd(ch.aum_usd)})`}
                              >
                                ↳ {ch.name} ({fmtUsd(ch.aum_usd)})
                              </button>
                            ))}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-2 whitespace-nowrap">
                        <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-slate-800">
                          <span
                            className="w-2 h-2 rounded-full"
                            style={{ backgroundColor: SEGMENT_COLORS[inst.segment] || '#64748B' }}
                          />
                          {SEGMENT_LABELS[inst.segment] || inst.segment}
                        </span>
                        <div className="text-[11px] text-slate-500 capitalize pl-3.5">
                          {fmtSubSegment(inst.sub_segment)}
                        </div>
                      </td>
                      <td className="py-2.5 px-2 text-right tabular-nums whitespace-nowrap">
                        <div className="font-semibold text-slate-900">
                          {fmtUsd(
                            bundleRelated && bnd && bnd.bundle_count > 1
                              ? bnd.bundle_aum_usd
                              : inst.aum_usd
                          )}
                        </div>
                        <div className="text-[11px] text-slate-400">
                          {bundleRelated && bnd && bnd.bundle_count > 1
                            ? `Lead ${fmtUsd(inst.aum_usd)}`
                            : inst.aum_as_of_year
                              ? `FY${inst.aum_as_of_year}`
                              : ''}
                        </div>
                      </td>
                      <td className="py-2.5 px-2 text-right whitespace-nowrap">
                        <ScoreBadge score={inst.opportunity_score} />
                      </td>
                      <td className="py-2.5 px-2 text-right whitespace-nowrap">
                        <FidelityBadge fidelity={inst.fidelity} />
                      </td>
                      <td className="py-2.5 px-2 max-w-[190px]">
                        {p?.current_ocio && (
                          <div className="text-xs font-medium text-slate-900 leading-snug">
                            <span className="text-[9px] font-semibold uppercase bg-amber-100 text-amber-900 border border-amber-200 px-1 py-0.5 rounded mr-1">
                              OCIO
                            </span>
                            {p.current_ocio}
                          </div>
                        )}
                        {p?.investment_consultant && (
                          <div className="text-xs text-slate-700 leading-snug mt-0.5">
                            <span className="text-[9px] font-semibold uppercase bg-slate-100 text-slate-700 border border-slate-300 px-1 py-0.5 rounded mr-1">
                              CONS
                            </span>
                            {p.investment_consultant}
                          </div>
                        )}
                        {!p?.current_ocio && !p?.investment_consultant && (
                          <span className="text-slate-400 text-[11px]">—</span>
                        )}
                      </td>
                      <td className="py-2.5 px-2 min-w-[125px]">
                        {alloc.length > 0 ? (
                          <div>
                            <div className="flex h-2 w-full rounded-full overflow-hidden bg-slate-100">
                              {alloc.map(([k, pct]) => (
                                <div
                                  key={k}
                                  style={{
                                    width: `${Math.max(2, pct)}%`,
                                    backgroundColor: ALLOC_COLORS[k] || '#64748B',
                                  }}
                                />
                              ))}
                            </div>
                            <div className="text-[10px] text-slate-500 mt-1 truncate tabular-nums">
                              {alloc
                                .slice(0, 2)
                                .map(([k, pct]) => `${k.replace(/_990/g, '').replace(/_/g, ' ')} ${pct.toFixed(0)}%`)
                                .join(' · ')}
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-400 text-[11px]">—</span>
                        )}
                      </td>
                      <td className="py-2.5 px-3 text-right tabular-nums whitespace-nowrap">
                        {p?.funded_ratio_pct != null && (
                          <div className="font-semibold text-slate-800">{p.funded_ratio_pct.toFixed(1)}% fnd</div>
                        )}
                        {p?.estimated_fee_bps != null && (
                          <div className="text-[11px] text-slate-500">
                            {p.estimated_fee_bps.toFixed(1)} bps
                          </div>
                        )}
                        {p?.funded_ratio_pct == null && p?.estimated_fee_bps == null && (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                    </tr>
                  )
                })}
            </tbody>
          </table>
        </div>

        {/* Pagination Footer */}
        <div className="border-t border-slate-200 px-3.5 py-2.5 bg-slate-50/70 flex items-center justify-between text-xs">
          <div className="tabular-nums text-slate-600">
            Showing <strong className="text-slate-900">{totalInst === 0 ? 0 : offset + 1}–{Math.min(offset + limit, totalInst)}</strong> of{' '}
            <strong className="text-slate-900">{totalInst.toLocaleString()}</strong> {bundleRelated ? 'bundled groups' : 'institutions'}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - limit))}
              className="px-3 py-1 rounded border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40 cursor-pointer"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={offset + limit >= totalInst}
              onClick={() => setOffset(offset + limit)}
              className="px-3 py-1 rounded border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40 cursor-pointer"
            >
              Next
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
