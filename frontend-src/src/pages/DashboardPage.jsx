import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Badge, Button, News, Notice, Page, Pager, Panel, Spinner } from '../components/ui'
import { day, daysUntil, formatMoney, getJson, sendJson } from '../lib/api'
import { said, t } from '../lib/language'
import { useServerPages } from '../lib/pages'

function dueText(loan) {
  const days = daysUntil(loan.due_date)
  if (loan.overdue) return ['bad', days === -1 ? t('1 day late') : t('{count} days late', { count: -days })]
  if (days === 0) return ['warn', t('Due today')]
  return [days <= 3 ? 'warn' : 'good', days === 1 ? t('1 day left') : t('{count} days left', { count: days })]
}

function LoanRow({ loan, money, onRenew }) {
  const [tone, text] = dueText(loan)
  return (
    <li className="py-4 first:pt-0 last:pb-0 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-0 flex-1 basis-60">
        <h3 className="font-semibold"><bdi>{loan.title}</bdi></h3>
        <p className="text-sm text-muted"><bdi>{loan.author}</bdi></p>
        <p className="mt-2 flex flex-wrap items-center gap-2 text-sm">
          <Badge tone={tone}>{text}</Badge> {t('Return by {date}', { date: day(loan.due_date) })}
        </p>
        {loan.late_fee > 0 && <p className="mt-1.5 text-sm text-bad">{t('Late fee so far: {amount}', { amount: money(loan.late_fee) })}</p>}
      </div>
      <div className="sm:max-w-56 sm:text-end">
        {loan.cannot_renew_because
          ? <p className="text-xs text-muted">{t('Cannot be renewed: {reason}', { reason: said(loan.cannot_renew_because) })}</p>
          : <Button small onClick={onRenew}>{t('Renew')}</Button>}
      </div>
    </li>
  )
}

function PastLoans({ onError }) {
  const { data, pager } = useServerPages('/api/library/account/history', 10, onError)
  if (!data?.total) return null
  return (
    <Panel title={t('Books I had before')}>
      <ul className="divide-y divide-line text-sm">
        {data.loans.map((loan) => (
          <li key={loan.id} className="py-2.5 first:pt-0 last:pb-0 flex flex-wrap justify-between gap-x-4">
            <span><bdi className="font-medium">{loan.title}</bdi> <bdi className="text-muted">{loan.author}</bdi></span>
            <span className="text-muted">{loan.status === 'lost' ? t('Lost') : t('Returned {date}', { date: day(loan.returned_at) })}</span>
          </li>
        ))}
      </ul>
      <Pager {...pager} />
    </Panel>
  )
}

export default function DashboardPage() {
  const [account, setAccount] = useState(null)
  const [news, setNews] = useState(null)

  const fail = useCallback((e) => setNews({ error: e.message }), [])
  useEffect(() => { getJson('/api/library/account').then(setAccount).catch(fail) }, [fail])

  const update = async (path, message) => {
    try {
      const updated = await sendJson(path)
      setAccount(updated)
      setNews({ message: message(updated) })
    } catch (e) {
      setNews({ error: e.message })
    }
  }

  const closeNews = () => setNews(null)
  if (!account) {
    return <Page title={t('My books')}><News news={news} onClose={closeNews} />{!news && <div className="flex justify-center py-16"><Spinner /></div>}</Page>
  }

  const money = (amount) => formatMoney(account.currency, amount)
  const ready = account.holds.filter((hold) => hold.status === 'ready')

  return (
    <Page
      title={t('My books')}
      about={[t('Card number {number}', { number: account.member_no }), t('{count} of {most} books borrowed', { count: account.loans.length, most: account.max_books }),
        account.expires_on && t('Member until {date}', { date: day(account.expires_on) })].filter(Boolean).join(' · ')}
    >
      <News news={news} onClose={closeNews} />
      {account.is_blocked && <Notice tone="bad">{t('Your membership is blocked. Please speak to a librarian.')}</Notice>}
      {ready.map((hold) => (
        <Notice key={hold.hold_id} tone="good">
          <strong>{t('{title} is ready for you.', { title: hold.title })}</strong> {t('Collect copy no. {number} at the desk by {date}.', { number: hold.accession_no, date: day(hold.pick_up_by) })}
        </Notice>
      ))}
      {account.balance > 0 && (
        <Notice>
          <strong>{t('You owe {amount}.', { amount: money(account.balance) })}</strong> {t('Please pay at the library desk before you borrow again.')}
          <ul className="mt-1.5">
            {account.fines.map((fine) => (
              <li key={fine.id}>{[money(fine.amount), t(fine.reason), fine.title, fine.note].filter(Boolean).map((part, i) => <span key={i}>{i > 0 && ' · '}<bdi>{part}</bdi></span>)}</li>
            ))}
          </ul>
        </Notice>
      )}

      <Panel title={t('Books I have')}>
        {account.loans.length === 0 ? (
          <div className="py-6 text-center">
            <p className="text-sm text-muted mb-4">{t('You have no books at home right now.')}</p>
            <Link to="/books" className="inline-block rounded-lg bg-brand hover:bg-brand-dark text-on-brand px-4 py-2.5 text-sm font-medium">{t('Find a book')}</Link>
          </div>
        ) : (
          <ul className="divide-y divide-line">
            {account.loans.map((loan) => (
              <LoanRow
                key={loan.id} loan={loan} money={money}
                onRenew={() => update(`/api/library/loans/${loan.id}/renew`, (updated) =>
                  t('Renewed "{title}". Return it by {date}.', { title: loan.title, date: day(updated.loans.find((l) => l.id === loan.id).due_date) }))}
              />
            ))}
          </ul>
        )}
      </Panel>

      {account.holds.length > 0 && (
        <Panel title={t('Reserved for me')}>
          <ul className="divide-y divide-line">
            {account.holds.map((hold) => (
              <li key={hold.hold_id} className="py-3 first:pt-0 last:pb-0 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="font-medium"><bdi>{hold.title}</bdi></p>
                  <p className="text-sm text-muted">{hold.status === 'ready' ? t('Ready until {date}', { date: day(hold.pick_up_by) }) : t('Waiting for a copy to come back')}</p>
                </div>
                <Button small onClick={() => update(`/api/library/holds/${hold.hold_id}/cancel`, () => t('Cancelled your reservation of "{title}".', { title: hold.title }))}>
                  {t('Cancel reservation')}
                </Button>
              </li>
            ))}
          </ul>
        </Panel>
      )}

      <PastLoans onError={fail} />
    </Page>
  )
}
