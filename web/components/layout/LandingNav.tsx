'use client'
import Link                from 'next/link'
import { usePathname }     from 'next/navigation'
import { isAuthenticated } from '@/lib/auth'

type NavItem = {
  href: string
  label: string
  locked?: boolean
}

const NAV: NavItem[] = [
  { href: '/factor-performance', label: 'Factor Performance' },
  { href: '/regime',             label: 'Regime Monitor' },
  { href: '/engine',             label: 'Replication Engine', locked: true },
  { href: '/model',              label: 'Model Portfolio',    locked: true },
  { href: '/notes',              label: 'Notes',              locked: true },
]

function LockIcon() {
  return (
    <svg width="9" height="9" viewBox="0 0 16 16" fill="none"
      stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
      <rect x="3" y="7" width="10" height="8" rx="1" />
      <path d="M5 7V5a3 3 0 0 1 6 0v2" />
    </svg>
  )
}

function NavLink({ item, isActive, authed }: { item: NavItem; isActive: boolean; authed: boolean }) {
  const isLocked = item.locked && !authed
  const cls = [
    'flex items-center gap-1.5 font-sans text-[11px] uppercase tracking-widest',
    isActive
      ? 'text-black font-bold border-b-2 border-accent pb-0.5'
      : 'text-gray-500 hover:text-black',
  ].join(' ')

  return (
    <Link href={item.href} className={cls}>
      {item.label}
      {isLocked && <LockIcon />}
    </Link>
  )
}

export default function LandingNav() {
  const pathname = usePathname()
  const authed   = isAuthenticated()

  return (
    <nav className="flex items-center gap-4">
      {NAV.map(item => (
        <NavLink
          key={item.href}
          item={item}
          isActive={pathname === item.href}
          authed={authed}
        />
      ))}
    </nav>
  )
}
