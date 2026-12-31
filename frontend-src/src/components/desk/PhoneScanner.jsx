import { Smartphone } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { sendJson } from '../../lib/api'
import { isUrdu, t } from '../../lib/language'
import { Button, Notice, Spinner } from '../ui'

/** Connects an Android phone, which then works like a barcode scanner on a cable. */
export default function PhoneScanner({ desk, scanner, report }) {
  const { key, online, phoneSeen, connect, disconnect } = scanner
  const dialog = useRef(null)
  const [code, setCode] = useState(null)
  const connected = online && phoneSeen

  const open = async () => {
    setCode(null)
    dialog.current.showModal()
    try {
      const answer = await sendJson(`${desk}/scanner`, { site: location.origin, key: key ?? '', urdu: isUrdu() })
      setCode(answer)
      connect(answer.key)
    } catch (error) {
      dialog.current?.close()
      report({ error: error.message })
    }
  }

  // The phone has read the code, so the page is free for the first book
  const wasConnected = useRef(connected)
  useEffect(() => {
    if (connected && !wasConnected.current) dialog.current.close()
    wasConnected.current = connected
  }, [connected])

  return (
    <>
      <Button small onClick={open} className="hidden sm:inline-flex">
        <Smartphone size={15} aria-hidden />
        {t(connected ? 'Phone scanner connected' : 'Use phone as scanner')}
        {connected && <span aria-hidden className="w-2 h-2 rounded-full bg-brand" />}
      </Button>
      <dialog ref={dialog} aria-labelledby="phone-title" className="m-auto w-[min(27rem,calc(100vw-2rem))] rounded-xl border border-line bg-card text-ink p-6 shadow-xl">
        <h2 id="phone-title" className="text-lg font-semibold">{t('Use an Android phone as barcode scanner')}</h2>
        {code && !code.reachable ? (
          <div className="mt-4">
            <Notice>Phones cannot reach the library program on this computer yet. Whoever installed it has to start it with --host 0.0.0.0.</Notice>
          </div>
        ) : (
          <>
            <p className="mt-2 text-sm text-muted">{t('Point the camera of the phone at this code and open the page it shows.')}</p>
            <div className="my-5 grid place-items-center min-h-60">
              {code ? (
                <svg viewBox={`-4 -4 ${code.size + 8} ${code.size + 8}`} role="img" aria-label={t('Code for the phone')} className="w-60 rounded-lg bg-white" shapeRendering="crispEdges">
                  <path d={code.qr} fill="#000" />
                </svg>
              ) : <Spinner />}
            </div>
            <p className="text-sm text-muted">
              {t('The phone and this computer have to be in the same network, for example the Wi-Fi of the library.')} <bdi className="break-all">{code?.address}</bdi>
            </p>
          </>
        )}
        <div className="mt-6 flex justify-end gap-2">
          {connected && <Button look="danger" onClick={() => { disconnect(); dialog.current.close() }}>Disconnect phone</Button>}
          <Button onClick={() => dialog.current.close()}>Close</Button>
        </div>
      </dialog>
    </>
  )
}
