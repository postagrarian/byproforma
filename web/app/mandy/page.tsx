import type { Metadata } from 'next'
import MandyWorkspace from '@/components/mandy/MandyWorkspace'

export const metadata: Metadata = {
  title: 'Mandy — OCIO Competitive Intelligence',
  description: 'Multi-agent institutional OCIO competitive intelligence database',
  robots: {
    index: false,
    follow: false,
  },
}

export default function MandyPage() {
  return <MandyWorkspace />
}
