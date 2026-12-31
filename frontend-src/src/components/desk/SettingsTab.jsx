import { Trash2, Upload } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import ConfirmModal from '../ConfirmModal'
import { formatMoney, getJson, request, sendJson } from '../../lib/api'
import { said, t } from '../../lib/language'
import { usePages, useServerPages } from '../../lib/pages'
import { useSession } from '../../lib/session'
import { Badge, Button, DataTable, DetailsForm, Pager, Panel, inputClass } from '../ui'

const KNOWLEDGE = '/api/library/admin/knowledge-base'
const NEW_CATEGORY = { name: '', max_books: 3, loan_days: 14, max_renewals: 1, fine_per_day: 10 }

function Categories({ desk, report, currency }) {
  const [categories, setCategories] = useState([])
  const [editing, setEditing] = useState(null)
  const load = useCallback(() => getJson(`${desk}/categories`).then(setCategories).catch((e) => report({ error: e.message })), [desk, report])
  useEffect(() => { load() }, [load])

  const save = async (values) => {
    try {
      const saved = await sendJson(editing.id ? `${desk}/categories/${editing.id}` : `${desk}/categories`, values, editing.id ? 'PUT' : 'POST')
      report({ message: t('Saved the rules for {name}.', { name: saved.name }) })
      setEditing(null)
      load()
    } catch (e) { report({ error: e.message }) }
  }

  return (
    <Panel
      title="Borrowing rules" about="Each kind of member has its own limits and late fee."
      actions={!editing && <Button small onClick={() => setEditing(NEW_CATEGORY)}>Add a kind of member</Button>}
    >
      {editing ? (
        <DetailsForm
          initial={editing} submitLabel="Save" onSubmit={save}
          fields={[
            { name: 'name', label: 'Name', required: true, maxLength: 50 },
            { name: 'max_books', label: 'Books at a time', type: 'number', min: 0, required: true },
            { name: 'loan_days', label: 'Days per loan', type: 'number', min: 1, required: true },
            { name: 'max_renewals', label: 'Renewals per loan', type: 'number', min: 0, required: true },
            { name: 'fine_per_day', label: t('Late fee per day ({currency})', { currency }), type: 'number', min: 0, step: '0.01', required: true },
          ]}
        >
          <Button onClick={() => setEditing(null)}>Cancel</Button>
        </DetailsForm>
      ) : (
        <DataTable
          columns={['Member', 'Books', 'Days', 'Renewals', 'Late fee', '']}
          rows={categories.map((c) => [
            <bdi className="font-medium">{t(c.name)}</bdi>, c.max_books, c.loan_days, c.max_renewals, t('{amount} a day', { amount: formatMoney(currency, c.fine_per_day) }),
            <div className="text-end"><Button small onClick={() => setEditing(c)}>Change</Button></div>,
          ])}
        />
      )}
    </Panel>
  )
}

function AssistantDocuments({ report }) {
  const [documents, setDocuments] = useState(null)
  const { shown, pager } = usePages(documents ?? [], 10)
  const [busy, setBusy] = useState('')
  const [question, setQuestion] = useState(null) // { title, message, confirmText, onConfirm }
  const picker = useRef(null)
  const load = useCallback(() => getJson(KNOWLEDGE).then((data) => setDocuments(data.documents)).catch((e) => report({ error: e.message })), [report])
  useEffect(() => { load() }, [load])

  const run = async (label, action, message) => {
    setBusy(label)
    try {
      await action()
      report({ message })
    } catch (e) {
      report({ error: e.message })
    } finally {
      setBusy('')
      load()
    }
  }

  const upload = (event) => {
    const files = [...event.target.files]
    event.target.value = ''
    if (!files.length) return
    run('Reading the documents…', async () => {
      for (const file of files) {
        const body = new FormData()
        body.append('file', file)
        await request(`${KNOWLEDGE}/upload`, { method: 'POST', body }).catch((e) => { throw new Error(`\u2068${file.name}\u2069: ${e.message}`) })
      }
    }, files.length === 1 ? t('The assistant now knows {name}.', { name: files[0].name }) : t('The assistant now knows {count} more documents.', { count: files.length }))
  }

  return (
    <Panel
      title="What the assistant knows" about="It answers questions about the library's rules from these documents."
      actions={<Button small look="main" disabled={Boolean(busy)} onClick={() => picker.current.click()}><Upload size={14} aria-hidden /> {t('Add documents')}</Button>}
    >
      <ConfirmModal isOpen={Boolean(question)} onClose={() => setQuestion(null)} {...question} />
      <input ref={picker} type="file" multiple className="hidden" aria-label={t('Choose documents')} accept=".txt,.pdf,.md,.docx,.csv,.json,.xlsx,.pptx" onChange={upload} />
      {busy && <p role="status" className="mb-3 text-sm text-muted animate-pulse">{said(busy)}</p>}
      {documents && (documents.length === 0
        ? <p className="text-sm text-muted">{t('No documents yet. Until you add some, the assistant cannot answer questions about the rules.')}</p>
        : (
          <ul className="divide-y divide-line">
            {shown.map((doc) => (
              <li key={doc.filename} className="flex items-center justify-between gap-3 py-1.5">
                <span className="text-sm font-medium min-w-0 break-words"><bdi>{doc.filename}</bdi></span>
                <button
                  type="button" aria-label={t('Delete {name}', { name: doc.filename })} title={t('Delete')} disabled={Boolean(busy)}
                  className="p-2.5 rounded-lg text-muted hover:text-bad hover:bg-bad-soft disabled:opacity-50"
                  onClick={() => setQuestion({
                    title: 'Delete this document?',
                    message: t('The assistant will no longer use "{name}".', { name: doc.filename }),
                    confirmText: 'Delete',
                    onConfirm: () => run('Deleting…', () => request(`${KNOWLEDGE}/file/${encodeURIComponent(doc.filename)}`, { method: 'DELETE' }), t('Deleted {name}.', { name: doc.filename })),
                  })}
                >
                  <Trash2 size={16} />
                </button>
              </li>
            ))}
          </ul>
        ))}
      <Pager {...pager} />
      {documents?.length > 0 && (
        <div className="mt-4 pt-4 border-t border-line flex flex-wrap items-center gap-3">
          <Button small disabled={Boolean(busy)} onClick={() => run('Reading every document again. This can take a minute…', () => sendJson(`${KNOWLEDGE}/reingest`), 'The assistant has read every document again.')}>
            Read all documents again
          </Button>
          <span className="text-xs text-muted">{t('Use this if its answers seem out of date.')}</span>
        </div>
      )}
    </Panel>
  )
}

function Librarians({ desk, report }) {
  const { user: me } = useSession()
  const [search, setSearch] = useState('')
  const [chosen, setChosen] = useState(null)
  const fail = useCallback((e) => report({ error: e.message }), [report])
  const text = search.trim()
  // Those who are librarians now, or anyone who matches the search
  const { data, reload, pager } = useServerPages(`${desk}/members?${text ? `q=${encodeURIComponent(text)}` : 'librarians=true'}`, 10, fail)

  const change = async () => {
    try {
      const saved = await sendJson(`/api/admin/users/${chosen.id}/role`, {}, 'PUT')
      report({ message: t(saved.is_admin ? '{name} is now a librarian.' : '{name} is no longer a librarian.', { name: saved.username }) })
      reload()
    } catch (e) { fail(e) }
  }

  return (
    <Panel title="Librarians" about="Librarians can use this desk and see every member's account.">
      <ConfirmModal
        isOpen={Boolean(chosen)} onClose={() => setChosen(null)} onConfirm={change}
        title={chosen?.is_admin ? 'Remove this librarian?' : 'Make this person a librarian?'}
        message={chosen?.is_admin ? t('{name} will only see their own books from now on.', { name: chosen.username }) : t('{name} will be able to change books, members and fines.', { name: `${chosen?.username} (${chosen?.email})` })}
        confirmText={chosen?.is_admin ? 'Remove' : 'Make librarian'}
      />
      <input type="search" aria-label={t('Find a person')} placeholder={t('Find a person to add')} className={`${inputClass} mb-3`} value={search} onChange={(e) => setSearch(e.target.value)} />
      <DataTable
        columns={['Name', '', '']} empty="Nobody matches."
        rows={(data?.members ?? []).map((u) => [
          <div><bdi className="font-medium">{u.full_name || u.username}</bdi><div className="text-xs text-muted"><bdi>{u.username} · {u.email}</bdi></div></div>,
          u.is_admin && <Badge tone="good">Librarian</Badge>,
          <div className="text-end">
            {u.id === me.id ? <span className="text-xs text-muted">{t('You')}</span>
              : <Button small onClick={() => setChosen(u)}>{u.is_admin ? 'Remove' : 'Make librarian'}</Button>}
          </div>,
        ])}
      />
      <Pager {...pager} />
    </Panel>
  )
}

export default function SettingsTab({ desk, report, currency }) {
  return (
    <div className="space-y-6 max-w-3xl">
      <Categories desk={desk} report={report} currency={currency} />
      <AssistantDocuments report={report} />
      <Librarians desk={desk} report={report} />
    </div>
  )
}
