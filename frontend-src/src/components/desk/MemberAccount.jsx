import { useState } from 'react'
import ConfirmModal from '../ConfirmModal'
import { day, download, formatMoney } from '../../lib/api'
import { said, status, t } from '../../lib/language'
import MemberPhoto from './MemberPhoto'
import { Badge, Button, DataTable, Panel, inputClass } from '../ui'

const FineReason = ({ fine }) => [t(fine.reason), fine.title, said(fine.note)].filter(Boolean).map((part, i) => (
  <span key={i}>{i > 0 && ' · '}<bdi>{part}</bdi></span>
))

/** A member's loans, holds and fines, with everything a librarian can do about them. */
export default function MemberAccount({ desk, member, act, onEdit, onPhotoChange, report }) {
  const [question, setQuestion] = useState(null) // { title, message, confirmText, run }
  const [charge, setCharge] = useState({ reason: 'damage', amount: '', note: '' })
  const amount = (value) => formatMoney(member.currency, value)
  const run = (path, body) => act(path, body).catch(() => {}) // act() already shows the error

  const printCard = () =>
    download(`${desk}/cards?numbers=${member.id}`, `card_${member.member_no}.pdf`).catch((e) => report({ error: e.message }))

  const addCharge = async (event) => {
    event.preventDefault()
    try {
      await act('/fines', { member_id: member.id, ...charge, note: charge.note.trim() || null })
      setCharge({ reason: 'damage', amount: '', note: '' })
    } catch { /* shown by act() */ }
  }

  const expired = member.expires_on && member.expires_on < new Date().toISOString().slice(0, 10)

  return (
    <Panel
      title={<><bdi>{member.full_name || member.username}</bdi> · {member.member_no}</>}
      actions={onEdit && (
        <>
          <Button small onClick={printCard}>Print card</Button>
          <Button small onClick={onEdit}>Change details</Button>
        </>
      )}
    >
      <ConfirmModal
        isOpen={Boolean(question)}
        onClose={() => setQuestion(null)}
        onConfirm={() => { question.run(); setQuestion(null) }}
        {...question}
      />
      <MemberPhoto desk={desk} member={member} onChange={onPhotoChange} report={report} />
      <div className="flex flex-wrap items-center gap-2 text-sm text-muted mb-5">
        {[t(member.category), member.roll_no, t('{count} of {most} books', { count: member.loans.length, most: member.max_books })].filter(Boolean).join(' · ')}
        {member.is_blocked && <Badge tone="bad">Blocked</Badge>}
        {expired && <Badge tone="bad">{t('Expired {date}', { date: day(member.expires_on) })}</Badge>}
        {member.balance > 0 && <Badge tone="warn">{t('Owes {amount}', { amount: amount(member.balance) })}</Badge>}
      </div>

      <h3 className="font-semibold text-sm mb-2">{t('On loan')}</h3>
      <DataTable
        columns={['No.', 'Title', 'Due', '']}
        empty="No books on loan."
        rows={member.loans.map((loan) => [
          loan.accession_no,
          <bdi>{loan.title}</bdi>,
          <span className={loan.overdue ? 'text-bad font-semibold' : ''}>
            <span className="whitespace-nowrap">{day(loan.due_date)}</span>{loan.late_fee > 0 && ` (${amount(loan.late_fee)})`}
          </span>,
          <div className="flex flex-wrap gap-1.5 justify-end">
            <Button small onClick={() => run('/return', { accession_no: loan.accession_no })}>Return</Button>
            <Button
              small
              disabled={Boolean(loan.cannot_renew_because)}
              title={loan.cannot_renew_because ?? undefined}
              onClick={() => run('/renew', { accession_no: loan.accession_no })}
            >
              Renew
            </Button>
            <Button
              small
              look="danger"
              onClick={() => setQuestion({
                title: 'Lost book',
                message: t('Mark "{title}" as lost and charge the member for it?', { title: loan.title }),
                confirmText: 'Mark as lost',
                run: () => run('/lost', { accession_no: loan.accession_no }),
              })}
            >
              Lost
            </Button>
          </div>,
        ])}
      />

      {member.holds.length > 0 && (
        <>
          <h3 className="font-semibold text-sm mt-5 mb-2">{t('Reserved')}</h3>
          <DataTable
            columns={['Title', 'Status', '']}
            rows={member.holds.map((hold) => [
              <bdi>{hold.title}</bdi>,
              hold.status === 'ready' ? t('No. {number} is kept until {date}', { number: hold.accession_no, date: day(hold.pick_up_by) }) : t('Waiting'),
              <div className="text-end"><Button small onClick={() => run(`/holds/${hold.hold_id}/cancel`)}>Cancel</Button></div>,
            ])}
          />
        </>
      )}

      <h3 className="font-semibold text-sm mt-5 mb-2">{t('Unpaid fines')}</h3>
      <DataTable
        columns={['Date', 'For', 'Amount', '']}
        empty="No unpaid fines."
        rows={member.fines.map((fine) => [
          <span className="whitespace-nowrap">{day(fine.created_at)}</span>,
          <FineReason fine={fine} />,
          amount(fine.amount),
          <div className="flex flex-wrap gap-1.5 justify-end">
            <Button small look="main" onClick={() => run(`/fines/${fine.id}/settle`, { settled_as: 'paid' })}>Paid</Button>
            <Button
              small
              onClick={() => setQuestion({
                title: 'Waive fine',
                message: t('Let the member off {amount}?', { amount: amount(fine.amount) }),
                confirmText: 'Waive',
                run: () => run(`/fines/${fine.id}/settle`, { settled_as: 'waived' }),
              })}
            >
              Waive
            </Button>
          </div>,
        ])}
      />

      <form onSubmit={addCharge} className="flex flex-wrap gap-2 mt-4">
        <select aria-label={t('Reason')} className={`${inputClass} !w-32`} value={charge.reason} onChange={(e) => setCharge({ ...charge, reason: e.target.value })}>
          <option value="damage">{t('Damage')}</option>
          <option value="other">{t('Other')}</option>
        </select>
        <input aria-label={t('Amount')} type="number" min="0.01" step="0.01" required placeholder={t('Amount ({currency})', { currency: member.currency })} className={`${inputClass} !w-32`} value={charge.amount} onChange={(e) => setCharge({ ...charge, amount: e.target.value })} />
        <input dir={charge.note ? 'auto' : undefined} aria-label={t('Note')} maxLength="255" placeholder={t('Note')} className={`${inputClass} flex-1 !w-auto min-w-[8rem]`} value={charge.note} onChange={(e) => setCharge({ ...charge, note: e.target.value })} />
        <Button type="submit">Add fine</Button>
      </form>

      {member.settled_fines.length > 0 && (
        <details className="mt-5">
          <summary className="font-semibold text-sm mb-2 cursor-pointer">{t('Paid and waived fines')} ({member.settled_fines.length})</summary>
          <DataTable
            key={member.id} pageSize={10}
            columns={['Date', 'For', 'Amount', 'Settled']}
            rows={member.settled_fines.map((fine) => [
              <span className="whitespace-nowrap">{day(fine.created_at)}</span>,
              <FineReason fine={fine} />,
              amount(fine.amount),
              `${status(fine.settled_as)} · ${day(fine.settled_at)}`,
            ])}
          />
        </details>
      )}
    </Panel>
  )
}
