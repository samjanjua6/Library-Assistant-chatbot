import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { day, download, getJson, sendJson } from '../../lib/api'
import { status, t } from '../../lib/language'
import { Button, DataTable, DetailsForm, ListAndDetail, Panel, inputClass } from '../ui'
import ImportPanel from './ImportPanel'

const bookFields = (currency) => [
  { name: 'title', label: 'Title', required: true },
  { name: 'author', label: 'Author', required: true },
  { name: 'alt_title', label: 'Title in the other script', hint: 'For example Bang-e-Dara for بانگ درا. A search finds both.' },
  { name: 'alt_author', label: 'Author in the other script' },
  { name: 'genre', label: 'Subject' },
  { name: 'call_number', label: 'Call number' },
  { name: 'isbn', label: 'ISBN' },
  { name: 'publisher', label: 'Publisher' },
  { name: 'place', label: 'Place of publication' },
  { name: 'year', label: 'Year', type: 'number', min: 0, max: 9999 },
  { name: 'edition', label: 'Edition' },
  { name: 'pages', label: 'Pages' },
  { name: 'language', label: 'Language' },
  { name: 'keywords', label: 'Keywords' },
  { name: 'price', label: t('Price in {currency} (charged if lost)', { currency }), type: 'number', min: 0, step: '0.01' },
]
const COPY_FIELDS = [
  { name: 'total_copies', label: 'Copies', type: 'number', min: 0, max: 500, required: true },
  { name: 'first_accession_no', label: 'First accession number', hint: 'Leave empty to use the next free number.', type: 'number', min: 1 },
]
const NEW_BOOK = { total_copies: 1 }
const NEW_COPIES = { count: 1 }
const STATUS_NAMES = { available: 'Available', missing: 'Missing', lost: 'Lost', withdrawn: 'Withdrawn', on_loan: 'On loan', on_hold: 'Reserved' }
const CHANGEABLE = ['available', 'missing', 'lost', 'withdrawn']

const MemberLink = ({ id, name, number }) => (
  <Link className="font-medium text-brand hover:underline" to={`/desk?tab=members&id=${id}`}><bdi>{name}</bdi> ({number})</Link>
)

export default function BooksTab({ desk, report, refresh, initialId, currency }) {
  const fields = bookFields(currency)
  const navigate = useNavigate()
  const [list, setList] = useState({ books: [], total: 0 })
  const [search, setSearch] = useState('')
  const [book, setBook] = useState(null)
  const [adding, setAdding] = useState(false)
  const [importing, setImporting] = useState(false)
  const [history, setHistory] = useState(null) // everyone who borrowed one of the copies

  const fail = useCallback((error) => report({ error: error.message }), [report])
  const load = useCallback(
    () => getJson(`${desk}/books?q=${encodeURIComponent(search)}`).then(setList).catch(fail), [desk, search, fail])
  const open = useCallback(
    (id) => getJson(`${desk}/books/${id}`).then((b) => { setBook(b); setAdding(false); setHistory(null) }).catch(fail), [desk, fail])
  useEffect(() => { load() }, [load])
  useEffect(() => { if (initialId) open(initialId) }, [initialId, open])

  const save = async (path, body, method, message) => {
    try {
      setBook(await sendJson(path, body, method))
      setAdding(false)
      setHistory(null)
      report({ message })
      load()
      refresh()
    } catch (error) { fail(error) }
  }

  const showHistory = (number) => getJson(`${desk}/copies/${number}/history`).then(setHistory).catch(fail)

  const printLabels = () => {
    const numbers = book.copies.filter((copy) => !['lost', 'withdrawn'].includes(copy.status)).map((copy) => copy.accession_no)
    download(`${desk}/labels?numbers=${numbers.join(',')}`, `labels_${book.id}.pdf`).catch(fail)
  }

  const exportRecord = () => download(`${desk}/export?book_id=${book.id}`, `book_${book.id}.mrc`).catch(fail)

  const close = () => {
    setBook(null)
    setAdding(false)
    if (initialId) navigate('/desk?tab=books', { replace: true }) // so that the same book can be opened again
  }

  const details = (values) => Object.fromEntries(fields.map(({ name }) => [name, values[name] ?? null]))

  const catalogue = (
    <Panel title={t(list.total === 1 ? '{count} title' : '{count} titles', { count: list.total })} actions={<><Button small onClick={() => { report(null); setImporting(true) }}>Import and export</Button><Button small look="main" onClick={() => { setAdding(true); setBook(null) }}>Add a book</Button></>}>
      <input
        type="search" dir={search ? 'auto' : undefined} aria-label={t('Search books')} placeholder={t('Title, author, subject, ISBN or accession number')}
        className={`${inputClass} mb-3`} value={search} onChange={(e) => setSearch(e.target.value)}
      />
      <DataTable
        columns={['Title', 'Available', '']}
        empty="No books found."
        rows={list.books.map((b) => [
          <div>
            <button type="button" className="font-medium text-start hover:underline" onClick={() => open(b.id)}><bdi>{b.title}</bdi></button>
            <div className="text-xs text-muted"><bdi>{b.author}</bdi></div>
          </div>,
          t('{count} of {all}', { count: b.available_copies, all: b.total_copies }),
          <div className="text-end"><Button small aria-label={t('Open {name}', { name: b.title })} onClick={() => open(b.id)}>Open</Button></div>,
        ])}
      />
      {list.total > list.books.length && (
        <p className="text-xs text-muted mt-3">{t('The newest {count} are shown. Search to find others.', { count: list.books.length })}</p>
      )}
    </Panel>
  )

  const detail = adding ? (
    <Panel title="Add a book">
      <DetailsForm
        key="new" fields={[...fields, ...COPY_FIELDS]} initial={NEW_BOOK} submitLabel="Add book"
        onSubmit={(v) => save('/api/library/admin/books', {
          ...details(v), total_copies: Number(v.total_copies), first_accession_no: v.first_accession_no ? Number(v.first_accession_no) : null,
        }, 'POST', t('Added "{title}".', { title: v.title }))}
      >
        <Button onClick={() => setAdding(false)}>Cancel</Button>
      </DetailsForm>
    </Panel>
  ) : book && (
    <>
      <Panel title={<bdi>{book.title}</bdi>} about={<bdi>{book.author}</bdi>} actions={<><Button small onClick={exportRecord}>Standard record</Button>{book.copies.length > 0 && <Button small onClick={printLabels}>Print labels</Button>}</>}>
        <DataTable
          columns={['No.', 'Status', 'With', '']}
          empty="No copies yet."
          rows={book.copies.map((copy) => [
            copy.accession_no,
            CHANGEABLE.includes(copy.status) ? (
              <select
                aria-label={t('Status of {number}', { number: copy.accession_no })} className={`${inputClass} !w-32 !px-2 !py-1.5`} value={copy.status}
                onChange={(e) => save(`${desk}/copies/${copy.accession_no}`, { status: e.target.value }, 'PUT', t('No. {number} is now: {word}.', { number: copy.accession_no, word: status(e.target.value) }))}
              >
                {CHANGEABLE.map((value) => <option key={value} value={value}>{t(STATUS_NAMES[value])}</option>)}
              </select>
            ) : <span className="whitespace-nowrap">{t(STATUS_NAMES[copy.status])}</span>,
            copy.holder && (
              <div>
                <MemberLink id={copy.holder.member_id} name={copy.holder.name} number={copy.holder.member_no} />
                <div className="text-xs text-muted">{t(copy.status === 'on_hold' ? 'kept until {date}' : 'due {date}', { date: day(copy.holder.until) })}</div>
              </div>
            ),
            <div className="text-end"><Button small aria-label={t('History of {number}', { number: copy.accession_no })} onClick={() => showHistory(copy.accession_no)}>History</Button></div>,
          ])}
        />
        {history && (
          <div className="mt-4 rounded-lg bg-soft p-4">
            <div className="flex justify-between items-center mb-2">
              <h3 className="font-semibold text-sm">{t('Who borrowed no. {number}', { number: history.accession_no })}</h3>
              <Button small onClick={() => setHistory(null)}>Close</Button>
            </div>
            <DataTable
              columns={['Member', 'Issued', 'Due', 'Returned']}
              empty="Nobody has borrowed this copy yet."
              rows={history.loans.map((loan) => [
                <MemberLink id={loan.member_id} name={loan.name} number={loan.member_no} />,
                day(loan.borrowed_at), day(loan.due_date),
                loan.returned_at ? day(loan.returned_at) : t(loan.status === 'lost' ? 'Lost' : 'On loan'),
              ])}
            />
          </div>
        )}
        <details className="mt-4">
          <summary className="cursor-pointer text-sm font-medium text-brand">{t('Add more copies')}</summary>
          <div className="mt-3">
            <DetailsForm
              key={book.copies.length} initial={NEW_COPIES} submitLabel="Add copies"
              fields={[{ ...COPY_FIELDS[0], name: 'count', label: 'How many', min: 1 }, COPY_FIELDS[1]]}
              onSubmit={(v) => save(`${desk}/books/${book.id}/copies`, {
                count: Number(v.count), first_accession_no: v.first_accession_no ? Number(v.first_accession_no) : null,
              }, 'POST', 'Added the copies.')}
            />
          </div>
        </details>
      </Panel>
      <Panel title="Book details">
        <DetailsForm
          fields={fields} initial={book} submitLabel="Save details"
          onSubmit={(v) => save(`${desk}/books/${book.id}`, details(v), 'PUT', t('Saved "{title}".', { title: v.title }))}
        />
      </Panel>
    </>
  )

  if (importing) {
    return (
      <ImportPanel
        desk={desk} report={report} onClose={() => { report(null); setImporting(false) }}
        onDone={(news) => { report(news); setImporting(false); load(); refresh() }}
      />
    )
  }
  return <ListAndDetail list={catalogue} detail={detail} onBack={close} empty="Open a book to see its copies and who has them." />
}
