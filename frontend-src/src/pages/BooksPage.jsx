import { Search } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Badge, Button, News, Page, Panel, Spinner, inputClass } from '../components/ui'
import { getJson, sendJson } from '../lib/api'
import { said, t } from '../lib/language'

const PAGE_SIZE = 20
const MINE = {
  borrowed: ['good', 'You have this book'],
  ready: ['good', 'Ready for you at the desk'],
  active: ['warn', 'You are in the queue'],
}

function BookRow({ book, onReserve }) {
  const [tone, text] = MINE[book.mine]
    ?? (book.available_copies > 0 ? ['good', t('{count} available', { count: book.available_copies })]
      : book.total_copies > 0 ? ['warn', 'All copies are out'] : [null, 'No copies'])
  return (
    <li className="py-4 first:pt-0 last:pb-0 flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
      <div className="min-w-0 flex-1 basis-60">
        <h2 className="font-semibold"><bdi>{book.title}</bdi></h2>
        {book.alt_title && <p className="text-sm"><bdi>{book.alt_title}</bdi></p>}
        <p className="text-sm text-muted"><bdi>{book.author}</bdi>{book.year && <> · {book.year}</>}</p>
        <p className="mt-1 text-sm text-muted">
          {book.genre && <bdi>{book.genre}</bdi>}{book.genre && book.call_number && ' · '}
          {book.call_number && t('Shelf mark {mark}', { mark: book.call_number })}
        </p>
      </div>
      <div className="flex items-center gap-3">
        <Badge tone={tone}>{t(text)}</Badge>
        {!book.mine && book.available_copies === 0 && book.total_copies > 0 && <Button small look="main" onClick={onReserve}>{t('Reserve')}</Button>}
      </div>
    </li>
  )
}

export default function BooksPage() {
  const [params, setParams] = useSearchParams()
  const search = params.get('q') ?? ''
  const [text, setText] = useState(search)
  const [result, setResult] = useState(null)
  const [shown, setShown] = useState(PAGE_SIZE)
  const [news, setNews] = useState(null)

  // Search shortly after the last key was pressed
  useEffect(() => {
    if (text.trim() === search) return
    const timer = setTimeout(() => {
      setShown(PAGE_SIZE)
      setParams(text.trim() ? { q: text.trim() } : {}, { replace: true })
    }, 300)
    return () => clearTimeout(timer)
  }, [text, search, setParams])

  const load = useCallback(
    () => getJson(`/api/library/books?limit=${Math.min(shown, 100)}&q=${encodeURIComponent(search)}`), [search, shown])
  useEffect(() => {
    let current = true // ignore a slow answer to an earlier search
    load().then((data) => current && setResult(data)).catch((e) => current && setNews({ error: e.message }))
    return () => { current = false }
  }, [load])

  const reserve = async (book) => {
    try {
      const { message } = await sendJson(`/api/library/books/${book.id}/reserve`)
      setNews({ message: said(message) })
      setResult(await load())
    } catch (e) {
      setNews({ error: e.message })
    }
  }

  return (
    <Page title={t('Find books')} about={t('To borrow a book, bring it to the library desk with your card.')}>
      <News news={news} onClose={() => setNews(null)} />
      <div className="relative">
        <Search size={20} aria-hidden className="absolute start-3.5 top-1/2 -translate-y-1/2 text-muted" />
        <input
          type="search" dir={text ? 'auto' : undefined} aria-label={t('Search the library')} placeholder={t('Title, author, subject or ISBN')} maxLength={200}
          className={`${inputClass} !ps-11 !py-3 !text-base`} value={text} onChange={(e) => setText(e.target.value)} autoFocus
        />
      </div>
      {!result && !news && <div className="flex justify-center py-16"><Spinner /></div>}
      {result && (result.total === 0 ? (
        <Panel>
          <div className="py-6 text-center text-sm">
            <p className="font-medium">{search ? t('The library has no book for "{search}".', { search }) : t('The library has no books yet.')}</p>
            {search && <p className="mt-1 text-muted">{t('Check the spelling or try fewer words.')} <Link to={`/chat?ask=${encodeURIComponent(t('I am looking for: {search}', { search }))}`} className="font-medium text-brand hover:underline">{t('Ask the assistant')}</Link></p>}
          </div>
        </Panel>
      ) : (
        <Panel>
          <p className="text-sm text-muted mb-4" aria-live="polite">
            {result.closest ? t('No book matches every word. These come closest.') : t(result.total === 1 ? '{count} book' : '{count} books', { count: result.total })}
          </p>
          <ul className="divide-y divide-line">
            {result.books.map((book) => <BookRow key={book.id} book={book} onReserve={() => reserve(book)} />)}
          </ul>
          {result.total > result.books.length && (
            <div className="mt-4 text-center">
              {result.books.length < 100
                ? <Button onClick={() => setShown((n) => n + PAGE_SIZE)}>{t('Show more')}</Button>
                : <p className="text-sm text-muted">{t('Type more words to narrow this down.')}</p>}
            </div>
          )}
        </Panel>
      ))}
    </Page>
  )
}
