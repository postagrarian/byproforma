'use client'
import { ETFConfig, SavedTilt } from '@/types'

interface Props {
  configs:      ETFConfig[]
  savedTilts:   SavedTilt[]
  activeTab:    string
  onSelect:     (tab: string) => void
  onDeleteTilt: (id: number) => void
}

// Shared item classes — horizontal strip on mobile, vertical column on lg+.
// The strip only shows the items themselves; section labels are lg-only.
const ITEM = 'shrink-0 lg:w-full text-left px-3 py-2 border-r lg:border-r-0 ' +
             'lg:border-b border-gray-100 font-sans text-xs tracking-widest uppercase ' +
             'whitespace-nowrap lg:whitespace-normal flex items-center justify-between gap-2'

export default function EngineSidebar({ configs, savedTilts, activeTab, onSelect, onDeleteTilt }: Props) {
  return (
    <aside className="shrink-0 border-b lg:border-b-0 lg:border-r border-black
                      lg:w-56 lg:sticky lg:top-6 lg:self-start lg:max-h-[calc(100vh-3rem)] lg:overflow-y-auto">
      <nav className="flex lg:flex-col overflow-x-auto lg:overflow-visible">

        {/* ── Replication portfolios ─────────────────────────────────────────── */}
        <div className="hidden lg:block px-3 pt-4 pb-1">
          <span className="font-sans text-[9px] text-gray-400 uppercase tracking-[0.18em]">
            Replication Portfolios
          </span>
        </div>
        {configs.map((c) => {
          const tab      = String(c.slot)
          const isActive = activeTab === tab
          const label    = c.isConfigured ? c.ticker : `Portfolio ${c.slot}`
          return (
            <button
              key={c.slot}
              onClick={() => onSelect(tab)}
              className={[
                ITEM,
                isActive
                  ? 'bg-black text-white'
                  : c.isConfigured
                    ? 'bg-white text-black hover:bg-gray-100'
                    : 'bg-white text-gray-400 hover:bg-gray-100',
              ].join(' ')}
            >
              <span className="truncate">{label}</span>
              <span className={`text-[9px] hidden lg:block ${isActive ? 'text-white/50' : 'text-gray-400'}`}>
                Slot {c.slot}
              </span>
            </button>
          )
        })}

        {/* ── Saved portfolios ──────────────────────────────────────────────── */}
        <div className="hidden lg:block px-3 pt-4 pb-1">
          <span className="font-sans text-[9px] text-gray-400 uppercase tracking-[0.18em]">
            Saved Portfolios
          </span>
        </div>
        {savedTilts.length === 0 && (
          <div className="hidden lg:block px-3 py-2 font-sans text-[10px] text-gray-300 uppercase tracking-widest">
            None yet
          </div>
        )}
        {savedTilts.map((t) => {
          const tab      = `saved_${t.id}`
          const isActive = activeTab === tab
          return (
            <div
              key={t.id}
              className={[
                ITEM,
                isActive ? 'bg-accent text-black' : 'bg-white hover:bg-gray-100',
              ].join(' ')}
            >
              <button
                onClick={() => onSelect(tab)}
                className={`flex items-center gap-2 min-w-0 flex-1 ${isActive ? 'text-black' : 'text-black'}`}
              >
                {t.isLive && (
                  <span className="w-1.5 h-1.5 rounded-full flex-shrink-0 bg-brand-mint ring-1 ring-black/40" />
                )}
                <span className="truncate">{t.name}</span>
              </button>
              <button
                onClick={(e) => {
                  e.stopPropagation()
                  if (confirm(`Delete "${t.name}"?`)) onDeleteTilt(t.id)
                }}
                className={`pl-2 text-xs flex-shrink-0 transition-none
                            ${isActive ? 'text-black/50 hover:text-black' : 'text-gray-300 hover:text-accent'}`}
                title="Delete"
              >
                ×
              </button>
            </div>
          )
        })}

        {/* ── Active Tilt action ────────────────────────────────────────────── */}
        <button
          onClick={() => onSelect('tilt')}
          className={[
            'shrink-0 lg:w-full px-3 py-2 mt-1 lg:mt-3 lg:border-t lg:border-gray-100',
            'font-sans text-xs tracking-widest uppercase whitespace-nowrap lg:whitespace-normal',
            'flex items-center gap-2',
            activeTab === 'tilt'
              ? 'bg-accent text-black'
              : 'bg-white text-accent hover:bg-accent hover:text-black',
          ].join(' ')}
        >
          + Active Tilt
        </button>

      </nav>
    </aside>
  )
}
