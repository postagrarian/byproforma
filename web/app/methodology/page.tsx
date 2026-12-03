import { readFileSync } from 'fs'
import { join }         from 'path'
import type { Metadata } from 'next'
import Image            from 'next/image'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm        from 'remark-gfm'
import LandingLayout    from '@/components/layout/LandingLayout'

export const metadata: Metadata = { title: 'Methodology — byProforma' }

const MD: Components = {
  h1: ({ children }) => (
    <h1 className="font-sans text-xl font-bold uppercase tracking-tight border-b border-black pb-2 mb-6 mt-10 first:mt-0">
      {children}
    </h1>
  ),
  h2: ({ children }) => (
    <h2 className="font-sans text-sm font-bold uppercase tracking-widest border-b border-gray-300 pb-1 mb-4 mt-10">
      {children}
    </h2>
  ),
  h3: ({ children }) => (
    <h3 className="font-sans text-xs font-bold uppercase tracking-widest mb-3 mt-6 text-gray-700">
      {children}
    </h3>
  ),
  p: ({ children }) => (
    <p className="font-sans text-xs leading-relaxed mb-4 text-gray-800">{children}</p>
  ),
  ul: ({ children }) => (
    <ul className="font-sans text-xs leading-relaxed mb-4 space-y-1 pl-5 list-disc marker:text-gray-400">{children}</ul>
  ),
  ol: ({ children }) => (
    <ol className="font-sans text-xs leading-relaxed mb-4 space-y-1 pl-5 list-decimal marker:text-gray-500">{children}</ol>
  ),
  li: ({ children }) => (
    <li className="font-sans text-xs text-gray-800 pl-1">{children}</li>
  ),
  strong: ({ children }) => <strong className="font-bold text-black">{children}</strong>,
  em: ({ children }) => <em className="italic text-gray-700">{children}</em>,
  pre: ({ children }) => (
    <pre className="bg-white border border-gray-200 px-4 py-3 font-sans text-xs overflow-x-auto mb-4 leading-relaxed whitespace-pre">
      {children}
    </pre>
  ),
  code: ({ children, className }) => {
    // Inside a pre (block) vs inline — check for language class or multiline
    const isBlock = !!className || String(children).includes('\n')
    return isBlock
      ? <code className="font-sans text-xs">{children}</code>
      : <code className="font-sans text-xs bg-gray-100 px-1 py-0.5">{children}</code>
  },
  table: ({ children }) => (
    <div className="overflow-x-auto mb-6">
      <table className="w-full font-sans text-xs border-collapse">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="border-b border-black">{children}</thead>,
  th: ({ children }) => (
    <th className="text-left py-1 pr-4 font-bold uppercase tracking-widest text-[10px]">{children}</th>
  ),
  td: ({ children }) => (
    <td className="py-1 pr-4 border-b border-gray-100 text-gray-700">{children}</td>
  ),
  hr: () => <hr className="border-0 border-t border-gray-200 my-8" />,
  blockquote: ({ children }) => (
    <blockquote className="border-l-4 border-black pl-5 my-6 font-sans text-sm text-black leading-relaxed">
      {children}
    </blockquote>
  ),
}

const QUOTES = [
  {
    quote: "Markets are efficient until they aren't.",
    name:  'Eugene F. Fama',
    title: 'University of Chicago',
    note:  'Nobel Prize in Economics, 2013',
    photo: '/fama-circle.png',
  },
  {
    quote: 'Just run the data through the sorts and see what loads.',
    name:  'Kenneth R. French',
    title: 'Dartmouth Tuck School of Business',
    note:  'Co-author, Fama-French Factor Models',
    photo: '/french-circle.png',
  },
]

export default function MethodologyPage() {
  const methodology = readFileSync(
    join(process.cwd(), 'content', 'methodology.md'),
    'utf-8'
  )
  // Split at the {QUOTES} marker to inject the quote boxes inline
  const [before, after = ''] = methodology.split('{QUOTES}')

  return (
    <LandingLayout>
      <article className="methodology">
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={MD}>{before}</ReactMarkdown>

        <div className="grid grid-cols-1 gap-4 my-10 sm:grid-cols-2">
          {QUOTES.map(({ quote, name, title, note, photo }) => (
            <div key={name} className="border border-black p-5 flex flex-col justify-between gap-4">
              <div>
                <span className="font-sans text-3xl text-gray-200 leading-none select-none">&ldquo;</span>
                <p className="font-sans text-sm leading-relaxed text-black -mt-2">{quote}</p>
                <span className="font-sans text-3xl text-gray-200 leading-none select-none float-right">&rdquo;</span>
              </div>
              <div className="border-t border-gray-200 pt-3 clear-both flex items-center gap-3">
                <Image
                  src={photo}
                  alt={name}
                  width={40}
                  height={40}
                  className="rounded-full flex-shrink-0 grayscale"
                />
                <div>
                  <p className="font-sans text-xs font-bold uppercase tracking-widest">{name}</p>
                  <p className="font-sans text-xs text-gray-500">{title}</p>
                  <p className="font-sans text-[10px] text-gray-400 uppercase tracking-widest mt-0.5">{note}</p>
                </div>
              </div>
            </div>
          ))}
        </div>

        <ReactMarkdown remarkPlugins={[remarkGfm]} components={MD}>{after}</ReactMarkdown>
      </article>
    </LandingLayout>
  )
}
