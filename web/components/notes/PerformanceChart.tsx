'use client'
import {
  ComposedChart, Bar, Cell, Line, XAxis, YAxis, ReferenceLine,
  ResponsiveContainer, Tooltip, Legend,
} from 'recharts'
import { PALETTE } from '@/lib/palette'

interface DataPoint {
  date:       string
  portfolio:  number | null
  sp500:      number | null
  etf:        number | null
}

interface Props {
  data:       DataPoint[]
  etfTicker:  string
  portfolioName: string
}

const BENCH_LABEL = 'S&P 500 (VOO)'
const TICK = { fontFamily: 'var(--font-dm-sans)', fontSize: 9, fill: '#9ca3af' }

function fmtPct(n: number, decimals = 2) {
  return `${n >= 0 ? '+' : ''}${n.toFixed(decimals)}%`
}

function fmtNum(n: number, decimals = 2) {
  return n.toFixed(decimals)
}

function signClass(n: number) {
  return n >= 0 ? 'text-black' : 'text-brand-orange'
}

// ── Weekly series ──────────────────────────────────────────────────────────────

interface WeekPoint {
  date:      string          // last session of the week
  relative:  number | null   // portfolio weekly return − VOO weekly return, pct points
  portfolio: number          // total return since inception, %
  sp500:     number          // total return since inception, %
  portWeek:  number | null   // weekly return, %
  spWeek:    number | null
  partial:   boolean         // week still in progress
}

// Monday of the week containing d (YYYY-MM-DD), as a sortable key.
function weekKey(d: string) {
  const dt = new Date(d + 'T00:00:00')
  dt.setDate(dt.getDate() - ((dt.getDay() + 6) % 7))
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`
}

// One point per week, taken at the week's last session. The first point is
// inception (t-0): both lines at 0% and no bar.
function buildWeekly(data: DataPoint[]): WeekPoint[] {
  const pts = data.filter((d): d is DataPoint & { portfolio: number; sp500: number } =>
    d.portfolio != null && d.sp500 != null)
  if (pts.length < 2) return []

  const base = pts[0]
  const out: WeekPoint[] = [{
    date: base.date, relative: null, portfolio: 0, sp500: 0, portWeek: null, spWeek: null, partial: false,
  }]

  let prev = base                      // last session of the previous week
  for (let i = 1; i < pts.length; i++) {
    const p = pts[i], next = pts[i + 1]
    if (next && weekKey(next.date) === weekKey(p.date)) continue   // not the week's last session

    const portWeek = (p.portfolio / prev.portfolio - 1) * 100
    const spWeek   = (p.sp500     / prev.sp500     - 1) * 100
    out.push({
      date:      p.date,
      relative:  portWeek - spWeek,
      portfolio: (p.portfolio / base.portfolio - 1) * 100,
      sp500:     (p.sp500     / base.sp500     - 1) * 100,
      portWeek, spWeek,
      // The latest week is complete only once its Friday session is in.
      partial:   !next && new Date(p.date + 'T00:00:00').getDay() !== 5,
    })
    prev = p
  }
  return out
}

// Symmetric axis bound so both axes share one zero line.
function bound(values: number[], step: number, floor: number) {
  const max = Math.max(floor, ...values.map(Math.abs))
  return Math.ceil((max * 1.1) / step) * step
}

const Tip = ({ active, payload }: any) => {
  if (!active || !payload?.length) return null
  const w: WeekPoint = payload[0].payload
  const dt = new Date(w.date + 'T00:00:00').toLocaleDateString('en-US',
    { month: 'short', day: 'numeric', year: 'numeric' })
  return (
    <div className="bg-white border border-black px-3 py-2 font-sans text-xs uppercase tracking-widest space-y-1">
      <div className="text-gray-400 font-bold">
        {w.relative == null ? `Inception · ${dt}` : `Week ${w.partial ? 'to' : 'ending'} ${dt}`}
      </div>
      {w.relative != null && (
        <div>
          vs VOO: <span className={w.relative >= 0 ? 'chip-gain px-1' : 'text-brand-orange'}>{fmtPct(w.relative)}</span>
          <span className="text-gray-400"> ({fmtPct(w.portWeek!)} vs {fmtPct(w.spWeek!)})</span>
        </div>
      )}
      <div style={{ color: PALETTE.orange }}>Portfolio total: {fmtPct(w.portfolio)}</div>
      <div style={{ color: PALETTE.slate }}>VOO total: {fmtPct(w.sp500)}</div>
    </div>
  )
}

// ── Stats computation ──────────────────────────────────────────────────────────

interface SeriesStats {
  totalReturn: number   // since inception, %
  vol:         number    // annualised daily-return std, %
  sharpe:      number    // annualised mean / std (rf = 0)
}

function computeSeriesStats(data: DataPoint[], key: 'portfolio' | 'sp500' | 'etf'): SeriesStats | null {
  const vals = data
    .map(d => d[key])
    .filter((v): v is number => v != null)

  if (vals.length < 2) return null

  // Daily returns from cumulative index
  const returns: number[] = []
  for (let i = 1; i < vals.length; i++) {
    if (vals[i - 1] !== 0) {
      returns.push(vals[i] / vals[i - 1] - 1)
    }
  }
  if (returns.length < 2) return null

  const totalReturn = (vals[vals.length - 1] / vals[0] - 1) * 100

  const n      = returns.length
  const mean    = returns.reduce((a, b) => a + b, 0) / n
  const variance = returns.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1)
  const std      = Math.sqrt(variance)
  const vol      = std * Math.sqrt(252) * 100
  const sharpe   = std > 0 ? (mean / std) * Math.sqrt(252) : 0

  return { totalReturn, vol, sharpe }
}

// Tracking error / information ratio of the portfolio vs its foundational ETF,
// from the daily active returns implied by the two index lines, since inception.
function computeActiveStats(data: DataPoint[]): { te: number; ir: number } | null {
  const pts = data.filter((d): d is DataPoint & { portfolio: number; etf: number } =>
    d.portfolio != null && d.etf != null)
  const active: number[] = []
  for (let i = 1; i < pts.length; i++) {
    active.push(
      pts[i].portfolio / pts[i - 1].portfolio - 1
      - (pts[i].etf / pts[i - 1].etf - 1)
    )
  }
  if (active.length < 2) return null

  const n        = active.length
  const mean     = active.reduce((a, b) => a + b, 0) / n
  const variance = active.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1)
  const te       = Math.sqrt(variance) * Math.sqrt(252) * 100
  if (te <= 0) return null
  const ir = (mean * 252 * 100) / te
  return { te, ir }
}

// ── Rolling excess return / alpha vs VOO ───────────────────────────────────────

interface WindowStats {
  label:     string
  portfolio: number          // window total return, %
  sp500:     number
  excess:    number          // portfolio − VOO, pct points
  beta:      number | null   // slope of daily portfolio returns on VOO's
  alpha:     number | null   // return not explained by beta, over the window, %
}

const WINDOWS = [
  { label: '1 Month',  days: 21  },
  { label: '3 Months', days: 63  },
  { label: '6 Months', days: 126 },
]
const MIN_BETA_DAYS = 15

function computeWindows(data: DataPoint[]): WindowStats[] {
  const pts = data.filter((d): d is DataPoint & { portfolio: number; sp500: number } =>
    d.portfolio != null && d.sp500 != null)
  const rp: number[] = [], rm: number[] = []
  for (let i = 1; i < pts.length; i++) {
    rp.push(pts[i].portfolio / pts[i - 1].portfolio - 1)
    rm.push(pts[i].sp500     / pts[i - 1].sp500     - 1)
  }
  const total = rp.length
  if (total < 2) return []

  const stat = (label: string, n: number): WindowStats => {
    const p = rp.slice(-n), m = rm.slice(-n)
    const cum  = (r: number[]) => (r.reduce((a, x) => a * (1 + x), 1) - 1) * 100
    const mean = (r: number[]) => r.reduce((a, x) => a + x, 0) / r.length
    const mp = mean(p), mm = mean(m)
    let cov = 0, varM = 0
    for (let i = 0; i < n; i++) { cov += (p[i] - mp) * (m[i] - mm); varM += (m[i] - mm) ** 2 }
    const beta  = n >= MIN_BETA_DAYS && varM > 0 ? cov / varM : null
    const alpha = beta != null ? (mp - beta * mm) * n * 100 : null
    const portfolio = cum(p), sp500 = cum(m)
    return { label, portfolio, sp500, excess: portfolio - sp500, beta, alpha }
  }

  return [
    // Trailing windows only once there is more history than the window itself.
    ...WINDOWS.filter(w => w.days < total).map(w => stat(w.label, w.days)),
    stat('Since Inception', total),
  ]
}

// ── Stats Tables ───────────────────────────────────────────────────────────────

function StatsTable({ data, portfolioName, etfTicker }: Props) {
  const portStats = computeSeriesStats(data, 'portfolio')
  const spStats   = computeSeriesStats(data, 'sp500')
  const etfStats  = computeSeriesStats(data, 'etf')
  const active    = computeActiveStats(data)

  if (!portStats && !spStats && !etfStats) return null

  const rows = [
    { label: portfolioName,       stats: portStats, color: PALETTE.orange, active },
    { label: BENCH_LABEL,         stats: spStats,   color: PALETTE.slate },
    { label: etfTicker || 'ETF',  stats: etfStats,  color: '#9ca3af' },
  ].filter(r => r.stats)

  const grid = 'grid grid-cols-[minmax(0,1fr)_repeat(5,minmax(0,3.5rem))] sm:grid-cols-[minmax(0,1fr)_5rem_5rem_5rem_4.5rem_4rem]'

  return (
    <div className="border-t border-gray-100 pt-4 mt-4">
      <p className="font-sans text-[10px] font-bold uppercase tracking-widest mb-3">
        Since Inception — Risk &amp; Return
      </p>
      <div className={grid}>
        {['', 'Total Return', 'Vol', 'Sharpe', 'TE', 'IR'].map((h, i) => (
          <p key={h || 'blank'} className={`font-sans text-[9px] font-bold uppercase tracking-widest pb-1 ${i > 0 ? 'text-right' : ''}`}>
            {h}
          </p>
        ))}
      </div>
      <div className="border-b border-gray-100" />
      {rows.map(({ label, stats, color, active }) => (
        <div key={label} className={`${grid} py-1.5 border-b border-gray-50 items-baseline`}>
          <div className="flex items-baseline gap-1.5">
            <span className="inline-block w-2 h-2 rounded-full flex-shrink-0" style={{ background: color }} />
            <span className="font-sans text-[10px] truncate">{label}</span>
          </div>
          <span className={`font-sans text-[10px] tabular-nums text-right ${signClass(stats!.totalReturn)}`}>
            {fmtPct(stats!.totalReturn)}
          </span>
          <span className="font-sans text-[10px] tabular-nums text-right text-gray-700">
            {fmtNum(stats!.vol)}
          </span>
          <span className={`font-sans text-[10px] tabular-nums text-right ${signClass(stats!.sharpe)}`}>
            {fmtNum(stats!.sharpe)}
          </span>
          {active ? (
            <>
              <span className="font-sans text-[10px] tabular-nums text-right text-gray-700">
                {fmtNum(active.te)}
              </span>
              <span className={`font-sans text-[10px] tabular-nums text-right ${signClass(active.ir)}`}>
                {fmtNum(active.ir)}
              </span>
            </>
          ) : (
            <>
              <span />
              <span />
            </>
          )}
        </div>
      ))}
      {active && (
        <p className="font-sans text-[9px] text-gray-400 mt-2 mb-0!">
          TE / IR — tracking error and information ratio vs the foundational ETF
          ({etfTicker || 'ETF'}), annualized from daily active returns since inception.
        </p>
      )}
    </div>
  )
}

function RollingTable({ data }: { data: DataPoint[] }) {
  const rows = computeWindows(data)
  if (!rows.length) return null

  const grid = 'grid grid-cols-[minmax(0,1fr)_repeat(5,minmax(0,3.6rem))] sm:grid-cols-[minmax(0,1fr)_4.5rem_4.5rem_4.5rem_4.5rem_3.5rem]'
  const cell = 'font-sans text-[10px] tabular-nums text-right'

  return (
    <div className="border-t border-gray-100 pt-4 mt-4">
      <p className="font-sans text-[10px] font-bold uppercase tracking-widest mb-3">
        Rolling Excess Return &amp; Alpha — vs VOO
      </p>
      <div className={grid}>
        {['', 'Portfolio', 'VOO', 'Excess', 'Alpha', 'Beta'].map((h, i) => (
          <p key={h || 'blank'} className={`font-sans text-[9px] font-bold uppercase tracking-widest pb-1 ${i > 0 ? 'text-right' : ''}`}>
            {h}
          </p>
        ))}
      </div>
      <div className="border-b border-gray-100" />
      {rows.map((r) => (
        <div key={r.label} className={`${grid} py-1.5 border-b border-gray-50 items-baseline`}>
          <span className="font-sans text-[10px] truncate">{r.label}</span>
          <span className={`${cell} ${signClass(r.portfolio)}`}>{fmtPct(r.portfolio)}</span>
          <span className={`${cell} ${signClass(r.sp500)}`}>{fmtPct(r.sp500)}</span>
          <span className={`${cell} font-bold ${signClass(r.excess)}`}>{fmtPct(r.excess)}</span>
          <span className={`${cell} font-bold ${r.alpha != null ? signClass(r.alpha) : 'text-gray-400'}`}>
            {r.alpha != null ? fmtPct(r.alpha) : '—'}
          </span>
          <span className={`${cell} text-gray-700`}>{r.beta != null ? fmtNum(r.beta) : '—'}</span>
        </div>
      ))}
      <p className="font-sans text-[9px] text-gray-400 mt-2 mb-0!">
        Trailing trading-day windows. Excess = portfolio return − VOO return.
        Alpha = return not explained by beta to VOO over the window (daily regression, not annualised).
      </p>
    </div>
  )
}

// ── Chart ──────────────────────────────────────────────────────────────────────

export default function PerformanceChart({ data, etfTicker, portfolioName }: Props) {
  if (!data.length) return null

  const weekly = buildWeekly(data)

  // Dynamic inception date from first data point
  const inceptionDate = new Date(data[0].date + 'T00:00:00').toLocaleDateString('en-US',
    { month: 'short', day: 'numeric', year: 'numeric' })

  // Both axes are symmetric around zero so they share a single zero line.
  // Steps are chosen so the half-way ticks land on clean values.
  const barMax  = bound(weekly.map(w => w.relative ?? 0), 1, 1)
  const lineMax = bound(weekly.flatMap(w => [w.portfolio, w.sp500]), 2, 2)
  const ticks   = (m: number) => [-m, -m / 2, 0, m / 2, m]

  // Label the first week-ending point of each month.
  const monthTicks = weekly
    .filter((w, i) => i > 0 && w.date.slice(0, 7) !== weekly[i - 1].date.slice(0, 7))
    .map(w => w.date)

  return (
    <div>
      <div className="flex items-baseline justify-between mb-4">
        <h3 className="font-sans text-xs uppercase tracking-widest">
          Weekly Performance vs VOO &amp; Total Return
        </h3>
        <span className="font-sans text-[10px] text-gray-400 uppercase tracking-widest">
          Inception: {inceptionDate}
        </span>
      </div>
      {weekly.length > 0 && (
        <ResponsiveContainer width="100%" height={260}>
          <ComposedChart data={weekly} margin={{ top: 8, right: 4, bottom: 4, left: 4 }} barCategoryGap="20%">
            <XAxis
              dataKey="date"
              tick={TICK} axisLine={false} tickLine={false}
              ticks={monthTicks}
              tickFormatter={(d: string) => new Date(d + 'T00:00:00')
                .toLocaleDateString('en-US', { month: 'short', year: '2-digit' })}
            />
            <YAxis
              yAxisId="rel" orientation="left"
              domain={[-barMax, barMax]} ticks={ticks(barMax)}
              tickFormatter={(v: number) => `${v > 0 ? '+' : ''}${v.toFixed(1)}%`}
              tick={TICK} axisLine={false} tickLine={false} width={44}
              label={{ value: 'WEEKLY VS VOO', angle: -90, position: 'insideLeft', offset: 2,
                       style: { ...TICK, textAnchor: 'middle', letterSpacing: '0.08em' } }}
            />
            <YAxis
              yAxisId="total" orientation="right"
              domain={[-lineMax, lineMax]} ticks={ticks(lineMax)}
              tickFormatter={(v: number) => `${v > 0 ? '+' : ''}${v.toFixed(0)}%`}
              tick={TICK} axisLine={false} tickLine={false} width={44}
              label={{ value: 'TOTAL RETURN', angle: 90, position: 'insideRight', offset: 2,
                       style: { ...TICK, textAnchor: 'middle', letterSpacing: '0.08em' } }}
            />
            <Tooltip content={<Tip />} cursor={{ fill: '#f3f4f6' }} />
            <ReferenceLine yAxisId="rel" y={0} stroke="#9ca3af" strokeWidth={0.75} />
            <Legend
              wrapperStyle={{ fontFamily: 'var(--font-dm-sans)', fontSize: 10,
                              textTransform: 'uppercase', letterSpacing: '0.08em' }}
              // Legend text in gray: the mint bar colour is unreadable as text.
              formatter={(value: string) => <span style={{ color: '#4b5563' }}>{value}</span>}
            />
            <Bar yAxisId="rel" dataKey="relative" name="Weekly vs VOO (left)" radius={0}
                 fill={PALETTE.mint} legendType="square" isAnimationActive={false}>
              {weekly.map((w) => (
                <Cell key={w.date}
                      fill={(w.relative ?? 0) >= 0 ? PALETTE.mint : PALETTE.orange}
                      opacity={w.partial ? 0.45 : 0.85} />
              ))}
            </Bar>
            <Line yAxisId="total" dataKey="portfolio" name="Portfolio total return (right)"
                  stroke={PALETTE.orange} strokeWidth={1.75} dot={false} isAnimationActive={false} />
            <Line yAxisId="total" dataKey="sp500" name="VOO total return (right)"
                  stroke={PALETTE.slate} strokeWidth={1.5} strokeDasharray="2 3" dot={false} isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      )}
      <RollingTable data={data} />
      <StatsTable data={data} etfTicker={etfTicker} portfolioName={portfolioName} />
    </div>
  )
}
