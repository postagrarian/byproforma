'use client'

import { useEffect, useRef, useState } from 'react'
import { PALETTE } from '@/lib/palette'

interface AgentOscillatorProps {
  activeJobCount?: number
  totalInstitutions?: number
  enrichedCount?: number
  compact?: boolean
}

const TELEMETRY_FEED = [
  { agent: 'FILING', msg: 'IRS 990-PF · PART II FMV ALLOCATION' },
  { agent: 'DOL-5500', msg: 'SCH.C CODES 27/28/51 · FEE RECON' },
  { agent: 'SERPER', msg: 'PDF SCAN · ACFR & IPS EXTRACTION' },
  { agent: 'NEWS-RSS', msg: 'P&I · AI-CIO · FIN NEWS MONITOR' },
  { agent: 'SEC-10K', msg: 'MASTER TRUST PENSION LOOK-THROUGH' },
  { agent: 'PPD-API', msg: 'PUBLIC DB CONSULTANT & GASB SYNC' },
  { agent: 'SYNTH', msg: 'OCIO OPPORTUNITY SCORE CALIBRATION' },
  { agent: 'INSUR', msg: 'GENERAL ACCOUNT EXTERNAL MGR SCAN' },
]

const AGENT_NODES = ['SCOUT', 'FILING', 'WEB', 'SYNTH']

export default function AgentOscillator({
  activeJobCount = 0,
  totalInstitutions = 0,
  enrichedCount = 0,
  compact = false,
}: AgentOscillatorProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const [tickIdx, setTickIdx] = useState(0)
  const [pulseRate, setPulseRate] = useState(24.4)
  const [activeNode, setActiveNode] = useState(0)

  const isTurbo = activeJobCount > 0

  // Cycle telemetry readout & active node indicator
  useEffect(() => {
    const intervalMs = isTurbo ? 1200 : 2600
    const id = window.setInterval(() => {
      setTickIdx((prev) => (prev + 1) % TELEMETRY_FEED.length)
      setActiveNode((prev) => (prev + 1) % AGENT_NODES.length)
      setPulseRate(Number((isTurbo ? 42 + Math.random() * 14 : 21 + Math.random() * 7).toFixed(1)))
    }, intervalMs)
    return () => window.clearInterval(id)
  }, [isTurbo])

  // 60fps dual-trace industrial oscilloscope canvas
  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    let rafId = 0
    let phase = 0
    let burst = 0

    const draw = () => {
      const dpr = window.devicePixelRatio || 1
      const rect = canvas.getBoundingClientRect()
      const w = Math.max(120, Math.floor(rect.width))
      const h = Math.max(44, Math.floor(rect.height))

      if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
        canvas.width = Math.floor(w * dpr)
        canvas.height = Math.floor(h * dpr)
      }

      ctx.save()
      ctx.scale(dpr, dpr)
      ctx.clearRect(0, 0, w, h)

      // Subtle oscilloscope graticule
      ctx.strokeStyle = '#ececec'
      ctx.lineWidth = 1
      const vSteps = 6
      for (let i = 1; i < vSteps; i++) {
        const x = Math.round((w / vSteps) * i) + 0.5
        ctx.beginPath()
        ctx.moveTo(x, 0)
        ctx.lineTo(x, h)
        ctx.stroke()
      }
      const midY = Math.round(h / 2) + 0.5
      ctx.strokeStyle = '#d4d4d4'
      ctx.setLineDash([2, 3])
      ctx.beginPath()
      ctx.moveTo(0, midY)
      ctx.lineTo(w, midY)
      ctx.stroke()
      ctx.setLineDash([])

      // Occasional organic research spike (packet burst)
      if (Math.random() < (isTurbo ? 0.08 : 0.025)) {
        burst = isTurbo ? 1.0 : 0.65
      }
      burst *= 0.94

      const speed = isTurbo ? 0.13 : 0.055
      phase += speed

      const ampBase = h * (isTurbo ? 0.30 : 0.22)
      const amp = ampBase * (1 + burst * 0.55)

      // Secondary harmonic trace (brand orange)
      ctx.beginPath()
      ctx.strokeStyle = PALETTE.orange
      ctx.lineWidth = 1.25
      for (let x = 0; x < w; x++) {
        const norm = x / w
        const env = Math.sin(norm * Math.PI)
        const y =
          midY +
          Math.sin(norm * 14 - phase * 1.35) * amp * 0.62 * env +
          Math.cos(norm * 29 + phase * 0.8) * amp * 0.22 * env
        if (x === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      }
      ctx.stroke()

      // Primary carrier trace (ink black) with synthetic packet-pulse modulation
      let leadX = w - 6
      let leadY = midY
      ctx.beginPath()
      ctx.strokeStyle = '#000000'
      ctx.lineWidth = 1.5
      for (let x = 0; x < w; x++) {
        const norm = x / w
        const env = 0.25 + 0.75 * Math.sin(norm * Math.PI)
        const pulseCenter = ((phase * 0.18) % 1.2) - 0.1
        const dist = norm - pulseCenter
        const packet = Math.exp(-(dist * dist) / 0.0045) * (isTurbo ? 1.2 : 0.85)
        const y =
          midY +
          (Math.sin(norm * 19 + phase) * 0.55 +
            Math.sin(norm * 43 - phase * 1.9) * 0.28 +
            Math.cos(norm * 7 + phase * 0.4) * 0.17) *
            amp *
            env *
            (1 + packet)
        if (x === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
        if (x === w - 6) {
          leadX = x
          leadY = y
        }
      }
      ctx.stroke()

      // Mint lock-on sweep dot at leading edge
      ctx.beginPath()
      ctx.arc(leadX, leadY, 3, 0, Math.PI * 2)
      ctx.fillStyle = PALETTE.mint
      ctx.fill()
      ctx.strokeStyle = '#000000'
      ctx.lineWidth = 1
      ctx.stroke()

      ctx.restore()
      rafId = window.requestAnimationFrame(draw)
    }

    rafId = window.requestAnimationFrame(draw)
    return () => window.cancelAnimationFrame(rafId)
  }, [isTurbo])

  const feed = TELEMETRY_FEED[tickIdx]

  if (compact) {
    return (
      <div className="flex items-center gap-3 border border-black px-2.5 py-1 bg-white">
        <span
          className="inline-block w-2 h-2 border border-black animate-pulse shrink-0"
          style={{ backgroundColor: PALETTE.mint }}
        />
        <canvas ref={canvasRef} className="w-24 h-7 block shrink-0" />
        <div className="min-w-0 leading-tight">
          <div className="text-[9px] uppercase tracking-[0.14em] font-bold">
            {isTurbo ? `SCRAPING (${activeJobCount} ACTIVE)` : 'MESH ACTIVE'} · {pulseRate} HZ
          </div>
          <div className="text-[10px] font-light text-black/70 truncate max-w-[220px]">
            {feed.agent} · {feed.msg}
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="border border-black bg-white p-2.5">
      <div className="flex items-center justify-between mb-1.5">
        <div className="flex items-center gap-1.5">
          <span
            className="inline-block w-2 h-2 border border-black animate-pulse"
            style={{ backgroundColor: PALETTE.mint }}
          />
          <span className="text-[9px] font-bold uppercase tracking-[0.14em]">
            {isTurbo ? 'AGENTS EXECUTING' : 'AGENT TELEMETRY'}
          </span>
        </div>
        <span className="text-[9px] tabular-nums font-light text-black/60">
          {pulseRate} HZ
        </span>
      </div>

      <div className="border border-black/20 bg-white">
        <canvas ref={canvasRef} className="w-full h-14 block" />
      </div>

      {/* 4-node agent bus LEDs */}
      <div className="grid grid-cols-4 gap-1 mt-2">
        {AGENT_NODES.map((node, idx) => {
          const lit = isTurbo || idx === activeNode
          return (
            <div
              key={node}
              className="border border-black/30 px-1 py-0.5 text-center text-[8px] uppercase tracking-[0.1em] font-bold flex items-center justify-center gap-1"
              style={lit ? { backgroundColor: PALETTE.mint, borderColor: '#000' } : undefined}
            >
              <span>{node}</span>
            </div>
          )
        })}
      </div>

      {/* Rotating live stream line */}
      <div className="mt-2 pt-1.5 border-t border-dashed border-black/30 leading-snug">
        <div className="text-[9px] uppercase tracking-[0.12em] font-bold text-brand-orange">
          {feed.agent}
        </div>
        <div className="text-[10px] font-light text-black/80 truncate" title={feed.msg}>
          {feed.msg}
        </div>
        {totalInstitutions > 0 && (
          <div className="text-[9px] tabular-nums font-light text-black/50 mt-1">
            {totalInstitutions.toLocaleString()} indexed · {enrichedCount.toLocaleString()} deep
          </div>
        )}
      </div>
    </div>
  )
}
