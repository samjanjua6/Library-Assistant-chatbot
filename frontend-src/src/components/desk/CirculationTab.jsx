import { useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { Link } from 'react-router-dom'
import { formatMoney, getJson } from '../../lib/api'
import { t } from '../../lib/language'
import MemberAccount from './MemberAccount'
import { Button, Panel, ScanBox } from '../ui'

/** What needs attention today. Each number opens the list behind it. */
function Today({ summary }) {
  const items = [
    ['On loan', summary.on_loan, 'on-loan'],
    ['Overdue', summary.overdue, 'overdue', summary.overdue > 0],
    ['Waiting to be collected', summary.waiting_for_pickup],
    ['Unpaid fines', formatMoney(summary.currency, summary.unpaid_fines), 'fines'],
  ]
  return (
    <ul className="grid grid-cols-2 lg:grid-cols-4 rounded-xl border border-line bg-line gap-px overflow-hidden">
      {items.map(([label, value, list, alarm]) => {
        const content = (
          <>
            <span className="block text-sm text-muted">{t(label)}</span>
            <span className={`block mt-0.5 text-xl font-bold ${alarm ? 'text-bad' : ''}`}>{value}</span>
          </>
        )
        return (
          <li key={label} className="bg-card">
            {list
              ? <Link to={`/desk?tab=reports&report=${list}`} className="block h-full px-4 py-3 hover:bg-soft">{content}</Link>
              : <div className="px-4 py-3">{content}</div>}
          </li>
        )
      })}
    </ul>
  )
}

/** Issue and return with a barcode scanner: scan the card, then the books. */
export default function CirculationTab({ desk, act, report, summary }) {
  const [member, setMember] = useState(null)
  const [found, setFound] = useState(null)
  const bookBox = useRef(null)

  const choose = async (id) => {
    const chosen = await getJson(`${desk}/members/${id}`)
    report(null)
    // Update the page at once: the book box can only take the cursor when it is on the page
    flushSync(() => { setMember(chosen); setFound(null) })
    bookBox.current?.focus()
  }

  const findMember = async (text) => {
    try {
      const { members, total } = await getJson(`${desk}/members?q=${encodeURIComponent(text)}`)
      if (members.length === 1) return await choose(members[0].id)
      if (!members.length) throw new Error(t('No member matches "{text}".', { text }))
      setFound({ members, total })
    } catch (error) {
      report({ error: error.message })
      throw error
    }
  }

  // A card from the phone scanner starts with that member, even while another one is open
  const takeCard = useRef(null)
  useEffect(() => { takeCard.current = findMember })
  useEffect(() => {
    const listen = ({ detail }) => { detail.done = takeCard.current(detail.text) }
    window.addEventListener('library-card', listen)
    return () => window.removeEventListener('library-card', listen)
  }, [])

  const actOnMember = async (path, body) => {
    const result = await act(path, body)
    setMember(result.member)
    return result
  }

  return (
    <>
      {summary && <Today summary={summary} />}
      <div className="grid lg:grid-cols-2 gap-6 items-start">
        <div className="space-y-6 min-w-0">
          <Panel title="Issue a book">
            {member ? (
              <div className="space-y-4">
                <div className="flex items-center justify-between gap-3 rounded-lg bg-brand-soft ps-4 pe-2 py-2">
                  <span className="text-sm min-w-0 break-words">{t('To {name}', { name: `${member.full_name || member.username} (${member.member_no})` })}</span>
                  <Button small onClick={() => setMember(null)}>Next member</Button>
                </div>
                <ScanBox
                  inputRef={bookBox} label="Scan the book" hint="Or type its accession number and press Enter."
                  placeholder="Accession number" buttonLabel="Issue"
                  onScan={(accession_no) => actOnMember('/issue', { member_id: member.id, accession_no })}
                />
              </div>
            ) : (
              <div className="space-y-4">
                <ScanBox
                  numeric={false} autoFocus label="Who is borrowing?" hint="Scan the library card, or type a name, email or roll number."
                  placeholder="M00012 or a name" buttonLabel="Find" onScan={findMember}
                />
                {found && (
                  <ul className="rounded-lg border border-line divide-y divide-line">
                    {found.members.map((m) => (
                      <li key={m.id}>
                        <button type="button" className="w-full px-4 py-2.5 text-start text-sm hover:bg-soft" onClick={() => choose(m.id).catch((e) => report({ error: e.message }))}>
                          <bdi className="font-medium">{m.full_name || m.username}</bdi> <bdi className="text-muted">{m.member_no} · {m.email}</bdi>
                        </button>
                      </li>
                    ))}
                    {found.total > found.members.length && (
                      <li className="px-4 py-2 text-xs text-muted">{t('{count} members match. Type more to narrow it down.', { count: found.total })}</li>
                    )}
                  </ul>
                )}
              </div>
            )}
          </Panel>
          <Panel title="Return a book">
            <ScanBox
              label="Scan the book" hint="Late fees are added by themselves." placeholder="Accession number" buttonLabel="Return"
              onScan={(accession_no) => actOnMember('/return', { accession_no })}
            />
          </Panel>
        </div>
        {member
          ? <MemberAccount desk={desk} member={member} act={actOnMember} />
          : <Panel><p className="text-sm text-muted">{t("Find a member or return a book to see the member's loans and fines here.")}</p></Panel>}
      </div>
    </>
  )
}
