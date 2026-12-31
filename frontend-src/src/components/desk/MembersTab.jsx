import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { getJson, sendJson } from '../../lib/api'
import { t } from '../../lib/language'
import MemberAccount from './MemberAccount'
import { Badge, Button, DataTable, DetailsForm, ListAndDetail, Panel, inputClass } from '../ui'

export default function MembersTab({ desk, act, report, refresh, initialId }) {
  const [list, setList] = useState({ members: [], total: 0 })
  const [search, setSearch] = useState('')
  const [categories, setCategories] = useState([])
  const [member, setMember] = useState(null)
  const [form, setForm] = useState(null) // 'new' or 'edit'
  const navigate = useNavigate()

  const fail = useCallback((error) => report({ error: error.message }), [report])
  const loadMembers = useCallback(
    () => getJson(`${desk}/members?q=${encodeURIComponent(search)}`).then(setList).catch(fail), [desk, search, fail])
  useEffect(() => { getJson(`${desk}/categories`).then(setCategories).catch(fail) }, [desk, fail])
  useEffect(() => { loadMembers() }, [loadMembers])

  const open = useCallback(
    (id) => getJson(`${desk}/members/${id}`).then((m) => { setMember(m); setForm(null) }).catch(fail), [desk, fail])
  useEffect(() => { if (initialId) open(initialId) }, [initialId, open])

  const close = () => {
    setMember(null)
    setForm(null)
    if (initialId) navigate('/desk?tab=members', { replace: true }) // so that the same member can be opened again
  }

  const memberFields = useMemo(() => [
    ...(form === 'new' ? [
      { name: 'username', label: 'Username', required: true, minLength: 3, maxLength: 50 },
      { name: 'email', label: 'Email', type: 'email', required: true },
      { name: 'password', label: 'First password', hint: 'Leave empty if they sign in with Google.', type: 'password', minLength: 6, autoComplete: 'new-password' },
    ] : []),
    { name: 'full_name', label: 'Full name', maxLength: 255 },
    { name: 'roll_no', label: 'Roll number', maxLength: 50 },
    { name: 'phone', label: 'Phone', maxLength: 50 },
    { name: 'category_id', label: 'Kind of member', options: categories.map((c) => [c.id, t(c.name)]) },
    { name: 'expires_on', label: 'Member until', hint: 'Leave empty for no end date.', type: 'date' },
    { name: 'is_blocked', label: 'Blocked from borrowing', type: 'checkbox' },
  ], [form, categories])
  const blank = useMemo(() => ({ category_id: categories[0]?.id }), [categories])

  const saveMember = async (values) => {
    try {
      const picked = Object.fromEntries(memberFields.map(({ name }) => [name, values[name] ?? null]))
      const body = { ...picked, is_blocked: Boolean(values.is_blocked) }
      const saved = form === 'new'
        ? await sendJson(`${desk}/members`, body)
        : await sendJson(`${desk}/members/${member.id}`, body, 'PUT')
      setMember(saved)
      setForm(null)
      report({ message: t('Saved {name}.', { name: `${saved.full_name || saved.username} (${saved.member_no})` }) })
      loadMembers()
      refresh()
    } catch (error) { fail(error) }
  }

  const list_ = (
    <Panel title={t(list.total === 1 ? '{count} member' : '{count} members', { count: list.total })} actions={<Button small look="main" onClick={() => { setMember(null); setForm('new') }}>Add a member</Button>}>
      <input
        type="search" dir={search ? 'auto' : undefined} aria-label={t('Search members')} placeholder={t('Name, email, roll number or card number')}
        className={`${inputClass} mb-3`} value={search} onChange={(e) => setSearch(e.target.value)}
      />
      <DataTable
        columns={['Name', 'Kind', '']}
        empty="No members found."
        rows={list.members.map((m) => [
          <div>
            <button type="button" className="font-medium text-start hover:underline" onClick={() => open(m.id)}><bdi>{m.full_name || m.username}</bdi></button>
            <div className="text-xs text-muted"><bdi>{m.member_no} · {m.email}</bdi></div>
          </div>,
          <span className="flex flex-wrap items-center gap-1.5">{t(m.category)}{m.is_blocked && <Badge tone="bad">Blocked</Badge>}</span>,
          <div className="text-end"><Button small aria-label={t('Open {name}', { name: m.full_name || m.username })} onClick={() => open(m.id)}>Open</Button></div>,
        ])}
      />
      {list.total > list.members.length && (
        <p className="text-xs text-muted mt-3">{t('The newest {count} are shown. Search to find others.', { count: list.members.length })}</p>
      )}
    </Panel>
  )

  const detail = form ? (
    <Panel title={form === 'new' ? 'Add a member' : t('Change {name}', { name: member.full_name || member.username })}>
      <DetailsForm key={form} fields={memberFields} initial={form === 'new' ? blank : member} submitLabel="Save" onSubmit={saveMember}>
        <Button onClick={() => setForm(null)}>Cancel</Button>
      </DetailsForm>
    </Panel>
  ) : member && (
    <MemberAccount
      desk={desk}
      member={member}
      report={report}
      onPhotoChange={setMember}
      onEdit={() => setForm('edit')}
      act={async (path, body) => {
        const result = await act(path, body)
        setMember(result.member)
        return result
      }}
    />
  )

  return <ListAndDetail list={list_} detail={detail} onBack={close} empty="Open a member to see their loans, fines and photo." />
}
