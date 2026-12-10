'use client'

import {
  MandyReportPdfsResponse,
  SEGMENT_LABELS,
  fmtUsd,
  isJpmorganFirm,
} from '@/lib/mandyApi'

interface ReportsTabProps {
  reportsData: MandyReportPdfsResponse | null
  reportSegment: string
  setReportSegment: (v: string) => void
  reportSearch: string
  setReportSearch: (v: string) => void
  parsedOnly: boolean
  setParsedOnly: (v: boolean) => void
  onSelectInstitution: (id: string) => void
}

function fmtEnrichedDate(iso?: string | null): string {
  if (!iso) return '—'
  const d = Date.parse(iso)
  if (Number.isNaN(d)) return iso.slice(0, 10)
  return new Date(d).toISOString().slice(0, 10)
}

export default function ReportsTab({
  reportsData,
  reportSegment,
  setReportSegment,
  reportSearch,
  setReportSearch,
  parsedOnly,
  setParsedOnly,
  onSelectInstitution,
}: ReportsTabProps) {
  const items = reportsData?.items ?? []

  return (
    <div className="space-y-4">
      {/* Summary + Filter Controls */}
      <div className="bg-white border border-slate-200 rounded-lg p-3.5 shadow-2xs flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-4 text-xs tabular-nums">
          <div>
            <span className="text-slate-500">Report PDFs: </span>
            <span className="font-semibold text-slate-900">{reportsData?.total ?? 0}</span>
          </div>
          <div>
            <span className="text-slate-500">Institutions: </span>
            <span className="font-semibold text-slate-900">{reportsData?.institution_count ?? 0}</span>
          </div>
          <div>
            <span className="text-slate-500">Parsed Allocation/OCIO: </span>
            <span className="font-semibold text-emerald-700">{reportsData?.parsed_count ?? 0}</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={reportSearch}
            onChange={(e) => setReportSearch(e.target.value)}
            placeholder="Search institution, report title, OCIO..."
            className="w-60 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs focus:border-slate-900 focus:outline-none"
          />
          <select
            value={reportSegment}
            onChange={(e) => setReportSegment(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-xs"
          >
            <option value="">All Segments</option>
            <option value="endowment_foundation">E&amp;F / Hospitals</option>
            <option value="public_db">Public DB</option>
            <option value="private_db">Private DB</option>
            <option value="insurance">Insurance</option>
          </select>
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-700 cursor-pointer select-none px-2">
            <input
              type="checkbox"
              checked={parsedOnly}
              onChange={(e) => setParsedOnly(e.target.checked)}
              className="rounded border-slate-300"
            />
            Parsed intel only
          </label>
        </div>
      </div>

      {/* Reports Table Sorted by Recency */}
      <div className="bg-white border border-slate-200 rounded-lg shadow-2xs overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50 text-slate-500 text-left text-[11px] font-semibold uppercase tracking-wider">
                <th className="py-2.5 px-3">Report Date</th>
                <th className="py-2.5 px-3">Investment Report PDF</th>
                <th className="py-2.5 px-3">Institution</th>
                <th className="py-2.5 px-2">Segment</th>
                <th className="py-2.5 px-2 text-right">AUM</th>
                <th className="py-2.5 px-3">OCIO / Consultant</th>
                <th className="py-2.5 px-3">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((r) => {
                const jpmOcio = r.current_ocio && isJpmorganFirm({ name: r.current_ocio })
                const jpmCons = r.investment_consultant && isJpmorganFirm({ name: r.investment_consultant })
                const isJpm = Boolean(jpmOcio || jpmCons)
                return (
                  <tr
                    key={`${r.institution_id}-${r.url}`}
                    className={isJpm ? 'bg-amber-50/70 hover:bg-amber-100/70' : 'hover:bg-slate-50'}
                  >
                    <td className="py-2.5 px-3 whitespace-nowrap tabular-nums">
                      <span
                        className={`inline-block px-2 py-0.5 rounded text-[11px] font-semibold ${
                          r.report_date
                            ? 'bg-slate-900 text-white'
                            : 'bg-slate-100 text-slate-500'
                        }`}
                      >
                        {r.report_date || 'Undated'}
                      </span>
                      <div className="text-[10px] text-slate-400 mt-0.5">
                        Enriched {fmtEnrichedDate(r.discovered_at)}
                      </div>
                    </td>
                    <td className="py-2.5 px-3 max-w-md">
                      <a
                        href={r.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-semibold text-blue-700 hover:text-blue-900 hover:underline line-clamp-2"
                      >
                        {r.title} ↗
                      </a>
                      <div className="text-[10px] text-slate-400 truncate mt-0.5">{r.url}</div>
                    </td>
                    <td className="py-2.5 px-3">
                      <button
                        type="button"
                        onClick={() => onSelectInstitution(r.institution_id)}
                        className="font-semibold text-slate-900 hover:underline cursor-pointer text-left"
                      >
                        {r.institution_name}
                      </button>
                      {r.state && (
                        <span className="text-[11px] text-slate-500 ml-1">({r.state})</span>
                      )}
                    </td>
                    <td className="py-2.5 px-2 text-[11px] text-slate-600 whitespace-nowrap">
                      {SEGMENT_LABELS[r.segment] || r.segment}
                    </td>
                    <td className="py-2.5 px-2 text-right tabular-nums font-semibold text-slate-900 whitespace-nowrap">
                      {fmtUsd(r.aum_usd)}
                    </td>
                    <td className="py-2.5 px-3 text-[11px] text-slate-700">
                      {r.current_ocio && (
                        <div className={jpmOcio ? 'font-semibold text-amber-800' : ''}>
                          {jpmOcio && (
                            <span className="inline-block px-1 mr-1 rounded text-[9px] bg-amber-500 text-white uppercase">
                              JPM
                            </span>
                          )}
                          OCIO: {r.current_ocio}
                        </div>
                      )}
                      {r.investment_consultant && (
                        <div className={jpmCons ? 'font-semibold text-amber-800' : 'text-slate-500'}>
                          Cons: {r.investment_consultant}
                        </div>
                      )}
                      {!r.current_ocio && !r.investment_consultant && '—'}
                    </td>
                    <td className="py-2.5 px-3 whitespace-nowrap">
                      {r.parsed_intel ? (
                        <span className="inline-block px-2 py-0.5 rounded text-[10px] font-semibold bg-emerald-100 text-emerald-800">
                          Parsed Intel
                        </span>
                      ) : (
                        <span className="inline-block px-2 py-0.5 rounded text-[10px] font-medium bg-slate-100 text-slate-600">
                          Discovered PDF
                        </span>
                      )}
                    </td>
                  </tr>
                )
              })}
              {items.length === 0 && (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-xs text-slate-500">
                    No investment report PDFs matched. Run Stage 2 enrichment to discover institutional PDFs.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
