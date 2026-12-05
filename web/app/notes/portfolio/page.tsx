'use client'
import { useEffect, useState } from 'react'
import { useRouter }           from 'next/navigation'
import Link                    from 'next/link'
import { isAuthenticated }      from '@/lib/auth'
import LandingLayout           from '@/components/layout/LandingLayout'
import ActiveTiltWizard        from '@/components/rebalance/ActiveTiltWizard'
import { SavedTilt, FactorLoading } from '@/types'

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000'

// ── Types ─────────────────────────────────────────────────────────────────────

interface Holding {
  ticker:         string
  name:           string
  sector:         string
  target_weight:  number
  current_weight: number | null
  drift_pp:       number | null
  return_pct:     number | null
}

interface LivePortfolio {
  portfolio_name:       string
  portfolio_id:         number
  rebalanced_date:      string
  as_of_date:           string | null
  foundational_ticker:  string
  foundational_slot:    number | null
  optimization_mode:    string
  portfolio_return_pct: number | null
  etf_return_pct:       number | null
  active_return_pct:    number | null
  tracking_error:       number | null
  information_ratio:    number | null
  stats_n_days:         number | null
  factor_loadings:      FactorLoading[]
  holdings:             Holding[]
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function fmtPct(n: number | null, digits = 2) {
  if (n == null) return '—'
  return `${n >= 0 ? '+' : ''}${n.toFixed(digits)}%`
}
function fmtWeight(n: number | null) {
  if (n == null) return '—'
  return `${(n * 100).toFixed(2)}%`
}
function fmtDrift(n: number | null) {
  if (n == null) return '—'
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}pp`
}
function fmtDate(d: string) {
  return new Date(d + 'T00:00:00').toLocaleDateString('en-US',
    { month: 'short', day: 'numeric', year: 'numeric' })
}

// P&L cell — gain is a mint chip, loss is orange text, flat otherwise
function Pnl({ n }: { n: number | null }) {
  if (n == null) return <span className="font-sans text-xs text-gray-400">—</span>
  if (n > 0)
    return <span className="chip-gain px-1 font-sans text-xs font-bold tabular-nums inline-block">
      {fmtPct(n)}
    </span>
  return <span className={`font-sans text-xs tabular-nums ${n < 0 ? 'text-brand-orange' : ''}`}>
    {fmtPct(n)}
  </span>
}

function fmtRatio(n: number | null) {
  if (n == null) return '—'
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}`
}

// ── Summary tile ──────────────────────────────────────────────────────────────

function Tile({ label, value, highlight }: { label: string; value: string; highlight?: boolean }) {
  return (
    <div className="text-right">
      <p className="font-sans text-[10px] text-gray-400 uppercase tracking-widest">{label}</p>
      <p className={`font-sans text-sm tabular-nums mt-0.5 ${highlight ? 'font-bold' : 'font-light'}`}>
        {value}
      </p>
    </div>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

export default function LivePortfolioPage() {
  const router = useRouter()
  const [data, setData]         = useState<LivePortfolio | null>(null)
  const [loading, setLoading]   = useState(true)
  const [error, setError]       = useState<string | null>(null)
  const [showRebalance, setShowRebalance] = useState(false)

  useEffect(() => {
    if (!isAuthenticated()) { router.replace('/'); return }
    load()
  }, [])

  async function load() {
    try {
      const res = await fetch(`${API_BASE}/public/live-portfolio`)
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        setError(body.detail || `Request failed (${res.status})`)
      } else {
        setData(await res.json())
      }
    } catch {
      setError('Could not reach the API')
    } finally {
      setLoading(false)
    }
  }

  const liveTilt: SavedTilt | null = data ? {
    id:                 data.portfolio_id,
    name:               data.portfolio_name,
    isLive:             true,
    runDate:            data.rebalanced_date,
    foundationalSlot:   data.foundational_slot ?? 0,
    foundationalTicker: data.foundational_ticker,
    optimizationMode:   data.optimization_mode,
    sectorWeights:      [],
    factorLoadings:     data.factor_loadings,
    portfolio:          [],
    factorRmse:         0,
    maxSectorDiff:      0,
    etfR2:              null,
    portfolioR2:        null,
  } : null

  const cols = 'grid grid-cols-[4rem_4rem_3.5rem_4.5rem] sm:grid-cols-[minmax(0,5rem)_minmax(0,1fr)_minmax(0,8rem)_4rem_4rem_4rem_5rem]'

  return (
    <LandingLayout>
      {/* Header + link back to Notes */}
      <div className="flex items-baseline justify-between mb-8">
        <div>
          <h2 className="font-sans text-lg font-bold uppercase tracking-tight mb-1">Live Portfolio</h2>
          <p className="font-sans text-xs text-gray-500 uppercase tracking-widest">
            {data
              ? `${data.portfolio_name} · Rebalanced ${fmtDate(data.rebalanced_date)}`
              : 'Target vs current weights · P&L since rebalance'}
          </p>
        </div>
        <div className="flex items-center gap-4">
          <button
            onClick={() => setShowRebalance(true)}
            disabled={!liveTilt}
            className="border border-black px-4 py-1.5 font-sans text-[10px] uppercase tracking-widest
                       bg-black text-white hover:bg-gray-800 disabled:opacity-40"
          >
            Rebalance
          </button>
          <Link
            href="/notes"
            className="font-sans text-[10px] uppercase tracking-widest text-gray-400 hover:text-black"
          >
            ← Notes
          </Link>
        </div>
      </div>

      {loading && (
        <p className="font-sans text-xs text-gray-400 uppercase tracking-widest">Loading…</p>
      )}

      {!loading && error && (
        <div className="border border-gray-200 p-8 text-center">
          <p className="font-sans text-xs text-gray-400 uppercase tracking-widest">{error}</p>
        </div>
      )}

      {!loading && data && (
        <>
          {/* Summary strip */}
          <div className="border border-gray-200 p-5 mb-8">
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-4">
              <div>
                <p className="font-sans text-[10px] text-gray-400 uppercase tracking-widest">
                  P&L Since Rebalance
                </p>
                <div className="mt-0.5">
                  <Pnl n={data.portfolio_return_pct} />
                </div>
              </div>
              <Tile
                label={`${data.foundational_ticker} Since Rebalance`}
                value={fmtPct(data.etf_return_pct)}
              />
              <Tile
                label="Active Return"
                value={fmtPct(data.active_return_pct)}
              />
              <Tile
                label={`Tracking Error · ${data.stats_n_days ?? 0}d`}
                value={data.tracking_error != null ? `${(data.tracking_error * 100).toFixed(2)}%` : '—'}
              />
              <Tile
                label={`Information Ratio · ${data.stats_n_days ?? 0}d`}
                value={fmtRatio(data.information_ratio)}
              />
              <Tile
                label={`Holdings · As of ${data.as_of_date ? fmtDate(data.as_of_date) : '—'}`}
                value={String(data.holdings.length)}
              />
            </div>
          </div>

          {/* Holdings table */}
          <div className={`${cols} mb-1 border-b border-black pb-1`}>
            {['Ticker', 'Name', 'Sector', 'Target', 'Current', 'Drift', 'P&L'].map((h, i) => (
              <p key={h}
                 className={`font-sans text-[10px] font-bold uppercase tracking-widest truncate
                             ${i === 1 || i === 2 ? 'hidden sm:block' : ''}
                             ${i >= 3 ? 'text-right' : ''} ${i === 0 || i === 6 ? '' : 'text-gray-400'}`}>
                {h}
              </p>
            ))}
          </div>

          <div className="divide-y divide-gray-100">
            {data.holdings.map((h) => (
              <div key={h.ticker} className={`${cols} items-baseline py-1.5`}>
                <span className="font-sans text-xs font-bold">{h.ticker}</span>
                <span className="hidden sm:block font-sans text-[10px] text-gray-400 truncate pr-4">{h.name}</span>
                <span className="hidden sm:block font-sans text-[10px] text-gray-400 truncate pr-4">{h.sector}</span>
                <span className="font-sans text-xs font-light tabular-nums text-right">
                  {fmtWeight(h.target_weight)}
                </span>
                <span className="font-sans text-xs font-light tabular-nums text-right">
                  {fmtWeight(h.current_weight)}
                </span>
                <span className={`font-sans text-xs font-light tabular-nums text-right
                                  ${h.drift_pp != null && Math.abs(h.drift_pp) >= 1 ? 'font-bold' : ''}`}>
                  {fmtDrift(h.drift_pp)}
                </span>
                <span className="text-right">
                  <Pnl n={h.return_pct} />
                </span>
              </div>
            ))}
          </div>

          <p className="font-sans text-[10px] text-gray-400 uppercase tracking-widest mt-4">
            Current weights drift daily with price moves · P&L is total return from the last
            close before rebalance to the latest close · Tracking error and information ratio
            are annualized from the portfolio's daily active returns vs {data.foundational_ticker}{' '}
            since rebalance
          </p>
        </>
      )}

      {showRebalance && liveTilt && (
        <ActiveTiltWizard
          tilt={liveTilt}
          onClose={() => setShowRebalance(false)}
          onCommitted={() => { setLoading(true); load() }}
        />
      )}
    </LandingLayout>
  )
}
