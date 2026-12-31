import { useEffect, useState } from 'react'
import { Brand, LanguageButton } from '../components/Layout'
import { Notice } from '../components/ui'
import { errorMessage } from '../lib/api'
import { t } from '../lib/language'

const STORES = [
  ['Google Play', 'https://play.google.com/store/apps/details?id=de.markusfisch.android.binaryeye'],
  ['F-Droid', 'https://f-droid.org/packages/de.markusfisch.android.binaryeye/'],
]

/** What a phone shows after it read the code at the desk. The key is behind the #, so it is not sent with the page. */
export default function ScannerPage() {
  const key = window.location.hash.slice(1)
  const [problem, setProblem] = useState(null)

  useEffect(() => {
    document.title = t('Phone scanner')
    fetch(`/api/library/scan/${encodeURIComponent(key)}`)
      .then(async (res) => setProblem(res.ok
        ? ((await res.json()).desk_open ? '' : 'Open the librarian desk on the computer before you scan.')
        : await errorMessage(res, 'This phone is no longer connected. Scan the code at the desk again.')))
      .catch(() => setProblem('The library cannot be reached. Check your internet connection and try again.'))
  }, [key])

  const callback = encodeURIComponent(`${window.location.origin}/api/library/scan/${key}`)
  const step = 'rounded-xl border border-line bg-card p-5'
  return (
    <div className="max-w-md mx-auto min-h-dvh px-5 py-4 space-y-5">
      <header className="flex items-center justify-between"><Brand /><LanguageButton /></header>
      <h1 className="text-2xl font-bold">{t('This phone as barcode scanner')}</h1>
      {problem !== null && <Notice tone={problem ? 'bad' : 'good'}>{problem || 'Connected to the librarian desk.'}</Notice>}
      {/iPhone|iPad/.test(navigator.userAgent) && <Notice>The scanner app only exists for Android phones.</Notice>}
      <section className={step}>
        <h2 className="font-semibold">{t('1. Install Binary Eye, only the first time')}</h2>
        <p className="mt-1 text-sm text-muted">{t('A free, open source scanner without advertising.')}</p>
        <p className="mt-3 flex gap-5">
          {STORES.map(([name, url]) => <a key={name} href={url} target="_blank" rel="noreferrer" className="py-2 text-sm font-semibold text-brand underline"><bdi>{name}</bdi></a>)}
        </p>
      </section>
      <section className={step}>
        <h2 className="font-semibold">{t('2. Scan')}</h2>
        <p className="mt-1 text-sm text-muted">{t('Allow the camera and confirm the address of the library. Then hold the phone over one barcode after another.')}</p>
        <a href={`binaryeye://scan?continuous=true&callback=${callback}`} className="mt-4 block rounded-lg bg-brand px-5 py-4 text-center font-semibold text-on-brand">
          {t('Start scanning')}
        </a>
      </section>
      <p className="text-sm text-muted">{t('Keep this page open, or bookmark it, to start again later.')}</p>
    </div>
  )
}
