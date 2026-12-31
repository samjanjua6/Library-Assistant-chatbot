import { useEffect, useState } from 'react'
import { day, download, getJson } from '../../lib/api'
import { said, status, t } from '../../lib/language'
import { Button, DataTable, Field, Panel, inputClass } from '../ui'

const daysAgo = (days) => new Date(Date.now() - days * 24 * 60 * 60 * 1000).toISOString().slice(0, 10)

const isDate = (value) => typeof value === 'string' && /^\d{4}-\d\d-\d\d$/.test(value)

export default function ReportsTab({ desk, report, initialReport }) {
  const [reports, setReports] = useState([])
  const [name, setName] = useState(initialReport ?? 'overdue')
  const [dates, setDates] = useState({ first_day: daysAgo(30), last_day: daysAgo(0) })
  const [result, setResult] = useState(null)

  const usesDates = reports.find((r) => r.name === name)?.uses_dates
  const ready = !usesDates || (dates.first_day && dates.last_day)
  const query = usesDates ? new URLSearchParams(dates).toString() : ''

  useEffect(() => {
    getJson(`${desk}/reports`).then(setReports).catch((e) => report({ error: e.message }))
  }, [desk, report])

  useEffect(() => {
    if (!reports.length || !ready) return
    let current = true // ignore a slow answer to an earlier choice
    getJson(`${desk}/reports/${name}?${query}`)
      .then((answer) => current && setResult(answer))
      .catch((e) => { if (current) { setResult(null); report({ error: e.message }) } })
    return () => { current = false }
  }, [desk, report, reports, name, query, ready])

  const dailyReport = () =>
    download('/api/admin/download-report', `library_report_${daysAgo(0)}.pdf`).catch((e) => report({ error: e.message }))
  const save = () =>
    download(`${desk}/reports/${name}?format=csv&${query}`, `${name}_${daysAgo(0)}.csv`).catch((e) => report({ error: e.message }))

  return (
    <Panel
      title={reports.find((r) => r.name === name)?.title ?? 'Reports'}
      actions={(
        <>
          <Button small title="What happened yesterday. Also sent to the library's report address, when email is set up" onClick={dailyReport}>Daily report (PDF)</Button>
          <Button small look="main" disabled={!result} onClick={save}>Download for Excel</Button>
        </>
      )}
    >
      <div className="flex flex-wrap gap-3 mb-5">
        <Field label="Report" className="w-60">
          <select className={inputClass} value={name} onChange={(e) => setName(e.target.value)}>
            {reports.map((r) => <option key={r.name} value={r.name}>{t(r.title)}</option>)}
          </select>
        </Field>
        {usesDates && [['first_day', 'From'], ['last_day', 'To']].map(([field, label]) => (
          <Field key={field} label={label}>
            <input type="date" className={inputClass} value={dates[field]} onChange={(e) => setDates({ ...dates, [field]: e.target.value })} />
          </Field>
        ))}
      </div>
      {result && (
        <>
          <p className="text-sm text-muted mb-3">
            {t(result.total === 1 ? '{count} entry' : '{count} entries', { count: result.total })}
            {result.total > result.rows.length && ` · ${t('The first {count} are shown; the download has all of them.', { count: result.rows.length })}`}
          </p>
          <DataTable columns={result.columns} rows={result.rows.map((row) => row.map((value, i) => {
            if (isDate(value)) return <span className="whitespace-nowrap">{day(value)}</span>
            const column = result.columns[i]
            if (column === 'Status' && value) return value.includes(': ') ? said(value) : status(value)
            if (column === 'Reason') return t(value)
            if (column === 'About') return status(value)
            return typeof value === 'string' ? <bdi>{value}</bdi> : value
          }))} />
        </>
      )}
    </Panel>
  )
}
