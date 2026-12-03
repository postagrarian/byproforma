import Image         from 'next/image'
import LandingNav    from './LandingNav'
import LogoutButton  from './LogoutButton'

export default function Header() {
  return (
    <header className="border-b border-black">
      <div className="max-w-5xl mx-auto px-6 flex items-center justify-between py-3">
        <div className="flex items-center gap-4">
          <Image
            src="/logo.png"
            alt="Proforma — Factor Replication Engine"
            height={40}
            width={194}
            className="object-contain object-left"
            priority
          />
          <LogoutButton />
        </div>
        <LandingNav />
      </div>
    </header>
  )
}
