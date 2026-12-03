'use client'
import { ETFConfig, SavedTilt } from '@/types'

interface Props {
  configs:      ETFConfig[]
  savedTilts:   SavedTilt[]
  activeTab:    string
  onSelect:     (tab: string) => void
  onDeleteTilt: (id: number) => void
}

export default function TabBar({ configs, savedTilts, activeTab, onSelect, onDeleteTilt }: Props) {
  return (
    <nav className="flex items-end border-b border-black">

      {/* Replication portfolio group */}
      <div className="flex flex-col">
        <div className="px-1 pb-0.5">
          <span className="font-sans text-[9px] text-gray-400 uppercase tracking-[0.18em]">
            Replication Portfolios
          </span>
        </div>
        <div className="flex">
          {configs.map((c) => {
            const tab      = String(c.slot)
            const isActive = activeTab === tab
            const label    = c.isConfigured ? c.ticker : `Portfolio ${c.slot}`
            return (
              <button
                key={c.slot}
                onClick={() => onSelect(tab)}
                className={[
                  'px-5 py-2 text-sm font-sans border-r border-black',
                  'tracking-widest uppercase transition-none',
                  isActive
                    ? 'bg-black text-white'
                    : 'bg-white text-black hover:bg-gray-100',
                ].join(' ')}
              >
                {label}
              </button>
            )
          })}
        </div>
      </div>

      {/* Saved portfolios group */}
      {savedTilts.length > 0 && (
        <>
          <div className="w-px self-stretch bg-gray-300 mx-2" />
          <div className="flex flex-col">
            <div className="px-1 pb-0.5">
              <span className="font-sans text-[9px] text-gray-400 uppercase tracking-[0.18em]">
                Saved Portfolios
              </span>
            </div>
            <div className="flex">
              {savedTilts.map((t) => {
                const tab      = `saved_${t.id}`
                const isActive = activeTab === tab
                return (
                  <div
                    key={t.id}
                    className={[
                      'flex items-center border-r border-black self-end',
                      isActive ? 'bg-accent' : 'bg-white hover:bg-accent/10',
                    ].join(' ')}
                  >
                    <button
                      onClick={() => onSelect(tab)}
                      className={[
                        'px-4 py-2 text-xs font-sans tracking-widest uppercase transition-none flex items-center gap-1.5',
                        isActive ? 'text-black' : 'text-accent',
                      ].join(' ')}
                    >
                      {t.isLive && (
                        <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 bg-brand-mint ring-1 ring-black/40`} />
                      )}
                      {t.name}
                    </button>
                    <button
                      onClick={(e) => {
                        e.stopPropagation()
                        if (confirm(`Delete "${t.name}"?`)) onDeleteTilt(t.id)
                      }}
                      className={[
                        'pr-3 py-2 text-xs transition-none',
                        isActive ? 'text-black/50 hover:text-black' : 'text-gray-300 hover:text-accent',
                      ].join(' ')}
                      title="Delete"
                    >
                      ×
                    </button>
                  </div>
                )
              })}
            </div>
          </div>
        </>
      )}

      {/* Active Tilt — pushed to far right, distinct filled button */}
      <div className="ml-auto flex items-center pb-1 pr-1">
        <button
          onClick={() => onSelect('tilt')}
          className={[
            'px-4 py-1.5 font-sans text-xs uppercase tracking-widest border transition-none',
            activeTab === 'tilt'
              ? 'bg-accent text-black border-accent'
              : 'bg-white text-accent border-accent hover:bg-accent hover:text-black',
          ].join(' ')}
        >
          + Active Tilt
        </button>
      </div>

    </nav>
  )
}
