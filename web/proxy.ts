import { NextRequest, NextResponse } from 'next/server'

/**
 * Next.js 16 proxy: rewrites unlisted `mandy.*` subdomain requests
 * (e.g. mandy.byproforma.com, mandy.localhost:3000) to the `/mandy` route
 * while keeping Mandy omitted from the public site nav and search indexes.
 */
export function proxy(request: NextRequest) {
  const host = (request.headers.get('host') || '').toLowerCase()
  const isMandySubdomain = host.startsWith('mandy.')

  if (!isMandySubdomain) {
    return NextResponse.next()
  }

  const { pathname } = request.nextUrl
  if (
    pathname.startsWith('/mandy') ||
    pathname.startsWith('/_next') ||
    pathname.startsWith('/api') ||
    pathname.includes('.')
  ) {
    return NextResponse.next()
  }

  const url = request.nextUrl.clone()
  url.pathname = pathname === '/' ? '/mandy' : `/mandy${pathname}`
  return NextResponse.rewrite(url)
}

export const config = {
  matcher: ['/((?!_next/static|_next/image|favicon.png).*)'],
}
