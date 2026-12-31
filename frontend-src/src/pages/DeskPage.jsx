import { useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import BooksTab from '../components/desk/BooksTab'
import CirculationTab from '../components/desk/CirculationTab'
import PhoneScanner from '../components/desk/PhoneScanner'
import MembersTab from '../components/desk/MembersTab'
import PrintingTab from '../components/desk/PrintingTab'
import ReportsTab from '../components/desk/ReportsTab'
import SettingsTab from '../components/desk/SettingsTab'
import StocktakeTab from '../components/desk/StocktakeTab'
import { DESK as MENU } from '../components/Layout'
import { News, Page } from '../components/ui'
import { getJson, sendJson } from '../lib/api'
import { t } from '../lib/language'
import { usePhoneScanner } from '../lib/scanner'

const DESK = '/api/library/desk'
const TABS = {
  circulation: CirculationTab, books: BooksTab, members: MembersTab, reports: ReportsTab,
  stocktake: StocktakeTab, printing: PrintingTab, settings: SettingsTab,
}

export default function DeskPage() {
  const [params] = useSearchParams()
  const [summary, setSummary] = useState(null)
  const [news, setNews] = useState(null) // { message, notes } or { error }
  const tab = TABS[params.get('tab')] ? params.get('tab') : 'circulation'
  const Tab = TABS[tab]
  const scanner = usePhoneScanner(setNews)

  const refresh = useCallback(() => {
    getJson(`${DESK}/summary`).then(setSummary).catch((e) => setNews({ error: e.message }))
  }, [])
  useEffect(() => { refresh() }, [refresh])
  useEffect(() => setNews(null), [tab])

  /** Do something at the desk and show its outcome. Rejects so that callers know it failed. */
  const act = useCallback(async (path, body) => {
    try {
      const result = await sendJson(`${DESK}${path}`, body)
      setNews(result)
      refresh()
      return result
    } catch (error) {
      setNews({ error: error.message })
      throw error
    }
  }, [refresh])

  return (
    <>
      {/* Phones have no menu at the side */}
      <nav className="lg:hidden flex gap-1 overflow-x-auto bg-card border-b border-line px-3 py-2">
        {MENU.map((item) => (
          <Link key={item.tab} to={item.to} aria-current={item.tab === tab ? 'page' : undefined} className={`px-3 py-2 rounded-lg text-sm font-medium whitespace-nowrap ${item.tab === tab ? 'bg-brand-soft text-brand' : 'text-muted'}`}>
            {t(item.label)}
          </Link>
        ))}
      </nav>
      <Page title={MENU.find((item) => item.tab === tab).label} actions={<PhoneScanner desk={DESK} scanner={scanner} report={setNews} />}>
        <News news={news} onClose={() => setNews(null)} />
        <Tab
          desk={DESK} act={act} report={setNews} refresh={refresh} summary={summary} currency={summary?.currency ?? 'Rs'}
          initialId={params.get('id')} initialReport={params.get('report')}
        />
      </Page>
    </>
  )
}
