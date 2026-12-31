import { useEffect, useRef } from 'react'
import { t } from '../lib/language'
import DeveloperDetails from './DeveloperDetails'

/** The assistant writes **bold**, *italic* and lists. */
function formatLine(line) {
  return line.split(/(\*\*.+?\*\*|\*[^*\s][^*]*\*)/g).map((part, i) => {
    if (/^\*\*.+\*\*$/.test(part)) return <strong key={i}>{part.slice(2, -2)}</strong>
    if (/^\*[^*]+\*$/.test(part)) return <em key={i}>{part.slice(1, -1)}</em>
    return part
  })
}

function FormattedText({ text }) {
  return text.split('\n').map((line, i) => {
    const clean = line.trim()
    if (!clean) return <div key={i} className="h-2" />
    const heading = clean.match(/^#{1,6}\s+(.*)/)
    if (heading) return <p key={i} dir="auto" className="font-semibold">{formatLine(heading[1])}</p>
    const item = clean.match(/^([*+-]|\d+[.)])\s+(.*)/)
    if (item) {
      return (
        <div key={i} dir="auto" className="flex gap-2 ps-1">
          <span className="text-muted">{/\d/.test(item[1]) ? item[1] : '•'}</span>
          <span className="flex-1 min-w-0">{formatLine(item[2])}</span>
        </div>
      )
    }
    return <p key={i} dir="auto">{formatLine(clean)}</p>
  })
}

/** borrowing_policies.txt becomes "Borrowing policies". */
function sourceName(source) {
  const name = source.replace(/\.\w{2,4}$/, '').replace(/[_-]+/g, ' ').trim()
  return name.charAt(0).toUpperCase() + name.slice(1)
}

function Message({ message }) {
  if (message.type === 'user') {
    return (
      <div className="flex justify-end">
        <p dir="auto" className="max-w-[85%] rounded-2xl rounded-ee-md bg-brand text-on-brand px-4 py-2.5 whitespace-pre-wrap break-words">{message.text}</p>
      </div>
    )
  }
  const sources = [...new Set((message.chunks ?? []).map((chunk) => sourceName(chunk.source)))]
  return (
    <div className="max-w-[95%] break-words space-y-1">
      <FormattedText text={message.text} />
      {sources.length > 0 && <p className="!mt-3 text-xs text-muted">{t('From: {sources}', { sources: sources.join(', ') })}</p>}
      {message.metrics && <DeveloperDetails metrics={message.metrics} chunks={message.chunks} />}
    </div>
  )
}

export default function MessageList({ messages, status }) {
  const end = useRef(null)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [messages, status])

  return (
    <div role="log" aria-live="polite" aria-label={t('Conversation')} className="space-y-6 leading-relaxed text-[0.95rem]">
      {messages.map((message) => <Message key={message.id} message={message} />)}
      {status && <p className="text-sm text-muted animate-pulse">{status}</p>}
      <div ref={end} />
    </div>
  )
}
