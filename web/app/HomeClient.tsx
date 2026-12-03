'use client'
import { useState }  from 'react'
import { useRouter } from 'next/navigation'
import Image         from 'next/image'
import { AUTH_KEY }  from '@/lib/auth'

export default function HomeClient() {
  const [password, setPassword] = useState('')
  const [error,    setError]    = useState('')
  const router = useRouter()

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    const correct = process.env.NEXT_PUBLIC_APP_PASSWORD ?? ''
    if (password === correct && correct !== '') {
      localStorage.setItem(AUTH_KEY, '1')
      router.push('/engine')
    } else {
      setError('Incorrect password.')
      setPassword('')
    }
  }

  return (
    <div className="relative h-dvh min-h-[420px] overflow-hidden bg-white">

      {/* Logo, tagline, password — top centre, above the skyline */}
      <main className="relative z-10 flex flex-col items-center px-6 pt-[9vh] text-center">
        <Image
          src="/logo.png"
          alt="Proforma Investment Research"
          width={1003}
          height={207}
          priority
          className="h-[clamp(44px,7vh,72px)] w-auto"
        />

        <p className="font-sans text-[15px] leading-snug text-gray-600 mt-5! mb-0! max-w-xl text-balance">
          An AI-powered sandbox for quantitative investment research and tools
        </p>

        <form onSubmit={handleSubmit} className="flex items-center justify-center gap-3 mt-6">
          <input
            type="password"
            value={password}
            onChange={(e) => { setPassword(e.target.value); setError('') }}
            placeholder="Password"
            aria-label="Password"
            autoFocus
            className="border border-black px-3 py-2 font-sans text-sm w-44 bg-white focus:outline-none focus:ring-1 focus:ring-black"
          />
          <button
            type="submit"
            className="border border-black bg-white px-4 py-2 font-sans text-xs uppercase tracking-widest hover:bg-black hover:text-white transition-none"
          >
            Enter
          </button>
        </form>
        {error && (
          <p className="font-sans text-xs text-brand-orange uppercase tracking-widest mt-3">
            {error}
          </p>
        )}
      </main>

      {/* Skyline — sky cut out, pinned to the bottom edge, full width.
          Wide screens trim the water; narrow screens trim the sides around the Empire State. */}
      <div className="pointer-events-none absolute inset-x-0 bottom-0 h-[clamp(34vh,38.75vw,66vh)]">
        <Image
          src="/skyline.webp"
          alt=""
          fill
          priority
          sizes="100vw"
          className="object-cover object-[58%_0%]"
        />
      </div>
    </div>
  )
}
