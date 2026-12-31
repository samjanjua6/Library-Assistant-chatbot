import { useCallback, useState } from 'react'
import ConfirmModal from '../ConfirmModal'
import { day, sendJson } from '../../lib/api'
import { said, t } from '../../lib/language'
import { useServerPages } from '../../lib/pages'
import { Button, DataTable, Pager, Panel, ScanBox } from '../ui'

export default function StocktakeTab({ desk, report, refresh }) {
  const [scans, setScans] = useState([])
  const [finishing, setFinishing] = useState(null) // whether to mark the rest as missing

  const fail = useCallback((error) => report({ error: error.message }), [report])
  // The answer also says how the count is going. Its pages are the copies that were not found yet
  const { data: state, reload, pager } = useServerPages(`${desk}/stocktake`, 50, fail)

  const scan = async (accession_no) => {
    try {
      const found = await sendJson(`${desk}/stocktake/scan`, { accession_no })
      setScans((old) => [found, ...old].slice(0, 20))
      report({ message: `${found.accession_no} · ${found.title}`, notes: found.note ? [found.note] : [] })
      reload()
    } catch (error) { fail(error); throw error }
  }

  const finish = async () => {
    const mark_missing = finishing
    setFinishing(null)
    try {
      report(await sendJson(`${desk}/stocktake/finish`, { mark_missing }))
      setScans([])
      reload()
      refresh()
    } catch (error) { fail(error) }
  }

  if (!state) return null
  if (!state.running) {
    return (
      <Panel title="Count the books on the shelves">
        <p className="text-sm text-muted mb-4">
          {t('Scan every book on the shelves. Afterwards you see which books were not found and can mark them as missing. The library can stay open while you count, and you can stop and carry on another day.')}
        </p>
        <Button look="main" onClick={() => sendJson(`${desk}/stocktake`).then(reload).catch(fail)}>Start stocktaking</Button>
      </Panel>
    )
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 items-start">
      <ConfirmModal
        isOpen={finishing !== null}
        onClose={() => setFinishing(null)}
        onConfirm={finish}
        title="Finish stocktaking"
        message={finishing
          ? t('Mark the {count} books that were not found as missing? Members can no longer borrow them.', { count: state.total })
          : 'Finish without changing any book?'}
        confirmText="Finish"
      />
      <Panel title={`${t('Started {date}', { date: day(state.started_at) })} · ${t('{count} scanned', { count: state.scanned })}`}>
        <ScanBox autoFocus label="Scan each book on the shelf" placeholder="Accession number" buttonLabel="Found" onScan={scan} />
        <div className="my-4">
          <DataTable
            columns={['No.', 'Title', '']}
            empty="Nothing scanned yet on this screen."
            rows={scans.map((s) => [s.accession_no, <bdi>{s.title}</bdi>, <span className="text-warn">{said(s.note)}</span>])}
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <Button look="main" onClick={() => setFinishing(true)}>Finish and mark missing</Button>
          <Button onClick={() => setFinishing(false)}>Finish without changes</Button>
        </div>
      </Panel>
      <Panel title={t('Not found yet: {count}', { count: state.total })}>
        <DataTable columns={['No.', 'Title']} empty="Every book was found." rows={state.not_found_copies.map((c) => [c.accession_no, <bdi>{c.title}</bdi>])} />
        <Pager {...pager} />
      </Panel>
    </div>
  )
}
