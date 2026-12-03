'use client'
import Link                from 'next/link'
import { usePathname }     from 'next/navigation'
import { useState, useRef, useEffect } from 'react'
import { isAuthenticated } from '@/lib/auth'

type NavItem = {
  href: string
  label: string
  locked?: boolean
}

type NavGroup = {
  label: string
  children: NavItem[]
}

type NavEntry = NavItem | NavGroup

const NAV: NavEntry[] = [
  { href: '/factor-performance', label: 'Factor Performance' },
  { href: '/regime',             label: 'Regime Monitor' },
  {
    label: 'Replication Engine',
    children: [
      { href: '/engine',      label: 'Replication Engine', locked: true },
      { href: '/methodology', label: 'Methodology' },
    ],
  },
  { href: '/model', label: 'Model Portfolio', locked: true },
  { href: '/notes', label: 'Notes',           locked: true },
]

const BASE_CLS     = 'flex items-center gap-1.5 font-sans text-[11px] uppercase tracking-widest'
const ACTIVE_CLS   = 'text-black font-bold border-b-2 border-accent pb-0.5'
const INACTIVE_CLS = 'text-gray-500 hover:text-black'

function LockIcon() {
  return (
    <svg width="9" height="9" viewBox="0 0 16 16" fill="none"
      stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
      <rect x="3" y="7" width="10" height="8" rx="1" />
      <path d="M5 7V5a3 3 0 0 1 6 0v2" />
    </svg>
  )
}

function ChevronDown() {
  return (
    <svg width="8" height="8" viewBox="0 0 16 16" fill="none"
      stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M4 6L8 10L12 6" />
    </svg>
  )
}

function NavLink({ item, isActive, authed }: { item: NavItem; isActive: boolean; authed: boolean }) {
  const isLocked = item.locked && !authed
  return (
    <Link href={item.href} className={`${BASE_CLS} ${isActive ? ACTIVE_CLS : INACTIVE_CLS}`}>
      {item.label}
      {isLocked && <LockIcon />}
    </Link>
  )
}

function NavDropdown({ entry, pathname, authed }: { entry: NavGroup; pathname: string; authed: boolean }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  // close on outside click
  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', handleClick)
    return () => document.removeEventListener('mousedown', handleClick)
  }, [])

  const isChildActive = entry.children.some(c => c.href === pathname)

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(o => !o)}
        className={`${BASE_CLS} cursor-pointer ${isChildActive ? ACTIVE_CLS : INACTIVE_CLS}`}
      >
        {entry.label}
        <ChevronDown />
      </button>

      {open && (
        <div role="menu" className="absolute top-full left-0 mt-2 bg-white border border-black py-1 min-w-[190px] z-50 shadow-sm">
          {entry.children.map(child => (
            <div
              key={child.href}
              className="px-3 py-1.5 hover:bg-gray-50"
              onClick={() => setOpen(false)}
            >
              <NavLink item={child} isActive={pathname === child.href} authed={authed} />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export default function LandingNav() {
  const pathname = usePathname()
  const authed   = isAuthenticated()

  return (
    <nav className="flex items-center gap-4">
      {NAV.map(entry => (
        'children' in entry
          ? <NavDropdown key={entry.label} entry={entry} pathname={pathname} authed={authed} />
          : <NavLink key={entry.href} item={entry} isActive={pathname === entry.href} authed={authed} />
      ))}
    </nav>
  )
}
