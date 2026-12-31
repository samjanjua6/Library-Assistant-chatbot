import { ArrowLeft, ChevronLeft, ChevronRight, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { said, t } from '../lib/language'
import { usePages } from '../lib/pages'
import { useSession } from '../lib/session'

export const inputClass =
  'w-full bg-card border border-line rounded-lg px-3 py-2.5 text-sm text-ink hover:border-muted focus:outline-none focus:border-brand focus:ring-2 focus:ring-brand-soft disabled:opacity-60'

const BUTTONS = {
  main: 'bg-brand hover:bg-brand-dark text-on-brand border-transparent',
  plain: 'bg-card hover:bg-soft text-ink border-line',
  danger: 'bg-card hover:bg-bad-soft text-bad border-line',
}

// Texts given to the parts below may be in English: said() finds their Urdu

export function Button({ look = 'plain', small, className = '', children, title, 'aria-label': label, ...props }) {
  return (
    <button
      type="button"
      className={`inline-flex items-center justify-center gap-2 rounded-lg border font-medium transition-colors disabled:opacity-50 disabled:pointer-events-none ${
        small ? 'px-3 py-1.5 text-xs' : 'px-4 py-2.5 text-sm'} ${BUTTONS[look]} ${className}`}
      title={said(title)}
      aria-label={said(label)}
      {...props}
    >
      {said(children)}
    </button>
  )
}

export const Spinner = () => (
  <span role="status" aria-label={t('Loading')} className="block w-8 h-8 rounded-full border-[3px] border-line border-t-brand animate-spin" />
)

/** The content of one page, with its title at the top. */
export function Page({ title, about, actions, children }) {
  const { site } = useSession()
  useEffect(() => { document.title = `${said(title)} · ${site.library}` }, [title, site.library])
  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-8 py-6 sm:py-8 space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">{said(title)}</h1>
          {about && <p className="mt-1 text-sm text-muted">{said(about)}</p>}
        </div>
        {actions}
      </div>
      {children}
    </div>
  )
}

const TONES = {
  good: 'bg-brand-soft text-brand border-brand',
  warn: 'bg-warn-soft text-warn border-warn',
  bad: 'bg-bad-soft text-bad border-bad',
}

/** What just happened. Stays in view while the page scrolls. news: { message, notes } or { error } */
export function News({ news, onClose }) {
  const tone = news?.error ? 'bad' : news?.notes?.length ? 'warn' : 'good'
  return (
    <div aria-live="assertive" className="sticky top-3 z-20 empty:hidden">
      {news && (news.error || news.message) && (
        <div className={`flex items-start gap-3 rounded-lg border px-4 py-3 text-sm shadow-lg ${TONES[tone]}`}>
          <div className="flex-1">
            {said(news.error ?? news.message)}
            {news.notes?.map((note) => <strong key={note} className="block mt-1">{said(note)}</strong>)}
          </div>
          <button type="button" onClick={onClose} aria-label={t('Close this message')} className="p-0.5 rounded"><X size={16} /></button>
        </div>
      )}
    </div>
  )
}

export function Notice({ tone = 'warn', children }) {
  return <div className={`rounded-lg px-4 py-3 text-sm ${TONES[tone]}`}>{said(children)}</div>
}

export function Badge({ tone, children }) {
  return (
    <span className={`inline-block rounded-md px-2 py-1 text-xs font-semibold whitespace-nowrap ${tone ? TONES[tone] : 'bg-soft text-muted'}`}>
      {said(children)}
    </span>
  )
}

export function Panel({ title, about, actions, children }) {
  return (
    <section className="bg-card border border-line rounded-xl p-4 sm:p-5 min-w-0">
      {(title || actions) && (
        <div className="flex flex-wrap justify-between items-start gap-3 mb-4">
          <div>
            <h2 className="text-base font-semibold">{said(title)}</h2>
            {about && <p className="mt-1 text-sm text-muted">{said(about)}</p>}
          </div>
          <div className="flex flex-wrap gap-2">{actions}</div>
        </div>
      )}
      {children}
    </section>
  )
}

/** A list with the opened item beside it. Phones have no room for both, so they show one at a time. */
export function ListAndDetail({ list, detail, empty, onBack }) {
  return (
    <div className="grid lg:grid-cols-2 gap-6 items-start">
      <div className={`flex-col gap-6 min-w-0 ${detail ? 'hidden lg:flex' : 'flex'}`}>{list}</div>
      <div className={`flex-col gap-6 min-w-0 ${detail ? 'flex' : 'hidden lg:flex'}`}>
        {detail && <Button small className="lg:hidden self-start" onClick={onBack}><ArrowLeft size={14} aria-hidden className="rtl:-scale-x-100" /> {t('Back to the list')}</Button>}
        {detail || <Panel><p className="text-sm text-muted">{said(empty)}</p></Panel>}
      </div>
    </div>
  )
}

export function Field({ label, hint, children, className = '' }) {
  return (
    <label className={`block text-sm font-medium ${className}`}>
      <span className="block mb-1.5">{said(label)}</span>
      {children}
      {hint && <span className="block mt-1 text-xs font-normal text-muted">{said(hint)}</span>}
    </label>
  )
}

/** A form whose values are kept here. fields: [{ name, label, hint, ...input props }] */
export function DetailsForm({ fields, initial, submitLabel, onSubmit, children }) {
  const [values, setValues] = useState(initial)
  const [busy, setBusy] = useState(false)
  useEffect(() => setValues(initial), [initial])

  const submit = async (event) => {
    event.preventDefault()
    setBusy(true)
    try {
      await onSubmit(values)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="grid grid-cols-1 sm:grid-cols-2 gap-4">
      {fields.map(({ name, label, hint, options, type = 'text', ...props }) => {
        const change = (value) => setValues((old) => ({ ...old, [name]: value }))
        if (type === 'checkbox') {
          return (
            <label key={name} className="flex items-center gap-2 text-sm font-medium self-end py-2.5">
              <input type="checkbox" className="w-4 h-4 accent-brand" checked={Boolean(values[name])} onChange={(e) => change(e.target.checked)} />
              {said(label)}
            </label>
          )
        }
        return (
          <Field key={name} label={label} hint={hint}>
            {options ? (
              <select className={inputClass} value={values[name] ?? ''} onChange={(e) => change(e.target.value)} {...props}>
                {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
              </select>
            ) : (
              <input type={type} dir={type === 'text' && values[name] ? 'auto' : undefined} className={inputClass} value={values[name] ?? ''} onChange={(e) => change(e.target.value)} {...props} />
            )}
          </Field>
        )
      })}
      <div className="sm:col-span-2 flex flex-wrap gap-2">
        <Button type="submit" look="main" disabled={busy}>{submitLabel}</Button>
        {children}
      </div>
    </form>
  )
}

/** A box for a barcode scanner, which types the number and presses Enter. */
export function ScanBox({ label, hint, placeholder, buttonLabel, onScan, look = 'main', numeric = true, inputRef, disabled, autoFocus }) {
  const [value, setValue] = useState('')
  const [state, setState] = useState('ready') // a phone scanner waits while it is 'busy'
  const busy = state === 'busy'

  const submit = async (event) => {
    event.preventDefault()
    const text = value.trim()
    if (!text || busy) return
    setState('busy')
    try {
      await onScan(numeric ? Number(text) : text)
      setValue('')
      setState('ready')
    } catch {
      event.target.querySelector('input').select() // already reported; let the next scan replace it
      setState('failed')
    }
  }

  return (
    <form onSubmit={submit} data-scan={state}>
      <Field label={label} hint={hint}>
        <div className="flex gap-2">
          <input
            ref={inputRef}
            className={inputClass}
            dir={value && !numeric ? 'auto' : undefined}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder={said(placeholder)}
            disabled={disabled}
            autoFocus={autoFocus}
            autoComplete="off"
            {...(numeric && { inputMode: 'numeric', pattern: '\\s*[0-9]{1,9}\\s*', title: t('The number on the label') })}
          />
          <Button type="submit" look={look} className="shrink-0" disabled={disabled || busy}>{buttonLabel}</Button>
        </div>
      </Field>
    </form>
  )
}

/** The first and last page and those around the present one, with 0 for a gap: 1 0 4 5 6 0 20 */
function pageNumbers(page, last) {
  if (last <= 7) return Array.from({ length: last }, (_, i) => i + 1)
  const from = Math.max(2, Math.min(page - 1, last - 4))
  const to = Math.min(last - 1, Math.max(page + 1, 5))
  const middle = Array.from({ length: to - from + 1 }, (_, i) => from + i)
  return [1, ...(from > 2 ? [0] : []), ...middle, ...(to < last - 1 ? [0] : []), last]
}

/** The pages of a long list. Shows nothing when one page is enough. See lib/pages.js */
export function Pager({ page, size, total, onPage }) {
  const box = useRef(null)
  const last = Math.ceil(total / size)
  if (last <= 1) return null

  const go = (next) => {
    onPage(next)
    const list = box.current.closest('section')
    if (list?.getBoundingClientRect().top < 0) list.scrollIntoView()
  }
  const look = 'grid place-items-center min-w-8 sm:min-w-9 h-9 px-1 rounded-lg text-sm font-medium'
  const step = (next, label, Icon) => (
    <button type="button" disabled={next < 1 || next > last} onClick={() => go(next)} title={t(label)} aria-label={t(label)} className={`${look} text-muted hover:bg-soft hover:text-ink disabled:opacity-40 disabled:pointer-events-none`}>
      <Icon size={18} className="rtl:-scale-x-100" />
    </button>
  )
  return (
    <nav ref={box} aria-label={t('Pages')} className="mt-4 pt-3 border-t border-line flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <p className="text-xs text-muted" aria-live="polite">
        {t('{first}–{last} of {total}', Object.fromEntries(Object.entries({
          first: (page - 1) * size + 1, last: Math.min(page * size, total), total,
        }).map(([name, number]) => [name, number.toLocaleString('en-US')])))}
      </p>
      <div className="flex flex-wrap items-center sm:gap-0.5">
        {step(page - 1, 'Previous page', ChevronLeft)}
        {pageNumbers(page, last).map((number, i) => (number ? (
          <button
            key={i} type="button" onClick={() => go(number)} aria-label={t('Page {number}', { number })} aria-current={number === page ? 'page' : undefined}
            className={`${look} ${number === page ? 'bg-brand-soft text-brand' : 'text-muted hover:bg-soft hover:text-ink'}`}
          >
            {number}
          </button>
        ) : <span key={i} aria-hidden className="px-0.5 text-muted">…</span>))}
        {step(page + 1, 'Next page', ChevronRight)}
      </div>
    </nav>
  )
}

/** All rows are given at once. A long table is shown page by page. */
export function DataTable({ columns, rows, empty = 'Nothing to show.', pageSize = 100 }) {
  const { shown, pager } = usePages(rows, pageSize)
  if (!rows.length) return <p className="text-sm text-muted py-2">{said(empty)}</p>
  return (
    <>
      <div className="overflow-x-auto -mx-1 px-1">
        <table className="w-full text-start text-sm border-collapse">
          <thead>
            <tr className="border-b border-line text-xs text-muted">
              {columns.map((column, i) => <th key={i} className="pb-2 pe-4 last:pe-0 text-start font-medium whitespace-nowrap">{said(column)}</th>)}
            </tr>
          </thead>
          <tbody>
            {shown.map((cells, i) => (
              <tr key={i} className="border-b border-line last:border-0">
                {cells.map((cell, j) => <td key={j} className="py-2.5 pe-4 last:pe-0 align-top">{cell}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pager {...pager} />
    </>
  )
}
