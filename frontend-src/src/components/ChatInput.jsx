import { ArrowUp, Paperclip } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { t } from '../lib/language'

const MAX_BYTES = 20 * 1024 * 1024
const FILE_TYPES = ['.pdf', '.docx', '.pptx', '.xlsx', '.csv', '.txt', '.md', '.json', '.jpg', '.jpeg', '.png', '.webp']

export default function ChatInput({ text, onChange, onSend, disabled, onFile, onProblem }) {
  const box = useRef(null)
  const picker = useRef(null)

  // The box grows with the text
  useEffect(() => {
    const fit = () => {
      if (!box.current) return
      box.current.style.height = 'auto'
      box.current.style.height = `${box.current.scrollHeight}px`
    }
    fit()
    document.fonts.ready.then(fit) // Urdu letters are taller than those of the font shown before it has loaded
  }, [text])

  const send = (event) => {
    event.preventDefault()
    if (text.trim() && !disabled) onSend(text.trim())
    box.current.focus()
  }

  const choose = (event) => {
    const [file] = event.target.files
    event.target.value = '' // so that the same file can be chosen again
    if (!file) return
    if (!FILE_TYPES.some((type) => file.name.toLowerCase().endsWith(type))) {
      onProblem(t('This kind of file cannot be read. Choose a PDF, Word, Excel, PowerPoint, text or picture file.'))
    } else if (file.size > MAX_BYTES) {
      onProblem(t('This file is too large. The limit is 20 MB.'))
    } else onFile(file)
  }

  return (
    <form onSubmit={send} className="flex items-end gap-1 rounded-xl border border-line bg-card p-1.5 focus-within:border-brand focus-within:ring-2 focus-within:ring-brand-soft">
      <input ref={picker} type="file" className="hidden" accept={FILE_TYPES.join(',')} onChange={choose} aria-label={t('Choose a file')} />
      <button type="button" onClick={() => picker.current.click()} title={t('Ask about a file')} aria-label={t('Ask about a file')} className="p-2.5 rounded-lg text-muted hover:bg-soft hover:text-ink">
        <Paperclip size={18} />
      </button>
      <textarea
        ref={box} rows={1} value={text} maxLength={2000} autoFocus dir={text ? 'auto' : undefined} aria-label={t('Your question')} placeholder={t('Ask about books, your loans or the rules')}
        className="flex-1 min-w-0 max-h-40 resize-none bg-transparent py-2 px-1 text-base sm:text-sm sm:leading-6 focus:outline-none"
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) send(e) }}
      />
      <button type="submit" disabled={disabled || !text.trim()} aria-label={t('Send')} className="p-2.5 rounded-lg bg-brand hover:bg-brand-dark text-on-brand disabled:opacity-40">
        <ArrowUp size={18} />
      </button>
    </form>
  )
}
