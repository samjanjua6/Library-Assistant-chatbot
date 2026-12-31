import { useCallback, useEffect, useRef, useState } from 'react'
import { t } from './language'

const KEY = 'zylo_scanner'
const pause = (ms) => new Promise((done) => setTimeout(done, ms))
const setInput = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set

/** A low tone: whoever holds the phone at the shelf is not looking at the screen. */
function errorTone() {
  try {
    const audio = new AudioContext()
    const tone = audio.createOscillator()
    tone.frequency.value = 220
    tone.connect(audio.destination)
    tone.start()
    tone.stop(audio.currentTime + 0.3)
    tone.onended = () => audio.close()
  } catch { /* no sound on this computer */ }
}

// The scan box that had the cursor last: a click elsewhere should not make a scan disappear
let lastBox = null
document.addEventListener('focusin', (event) => { lastBox = event.target.closest('form[data-scan]') ?? lastBox })

/**
 * Do what a barcode scanner on a cable does: type into the box with the cursor and press Enter.
 * Throws a message when there is no place for the number. Gives false when the page refused it.
 */
export async function typeScan(text) {
  if (document.querySelector('dialog[open]')) throw new Error(t('Answer the question on the screen first, then scan again.'))

  // A library card always means the next member, whichever box has the cursor
  if (/^M\d+$/i.test(text)) {
    const card = new CustomEvent('library-card', { detail: { text } })
    window.dispatchEvent(card)
    if (card.detail.done) return card.detail.done.then(() => true, () => false)
  }

  const active = document.activeElement
  const form = active?.closest('form[data-scan]')
    ?? (active?.matches('main input:is([type=text], [type=search], :not([type]))') ? null
      : lastBox?.isConnected ? lastBox : document.querySelector('main form[data-scan]'))
  const input = form?.querySelector('input') ?? (active?.matches('main input') ? active : document.querySelector('main input[type=search]'))
  if (!input || input.disabled) throw new Error(t('Click the box where the number belongs, then scan again.'))

  setInput.call(input, text)
  input.dispatchEvent(new Event('input', { bubbles: true }))
  await pause(0) // until the page knows the new text
  if (!form) return true
  if (!form.checkValidity()) {
    input.select()
    throw new Error(t('{text} is not an accession number. Scan the label of the library, not the ISBN.', { text }))
  }
  form.requestSubmit()
  await pause(0)
  // Books can be scanned faster than the server answers, so the next one waits its turn
  while (form.isConnected && form.dataset.scan === 'busy') await pause(20)
  return !(form.isConnected && form.dataset.scan === 'failed')
}

/** Barcodes from a phone, for as long as the desk is open. */
export function usePhoneScanner(report) {
  const [key, setKey] = useState(() => localStorage.getItem(KEY))
  const [online, setOnline] = useState(false)
  const [phoneSeen, setPhoneSeen] = useState(!!key) // only a key that a phone has used is kept
  const queue = useRef(Promise.resolve())

  const disconnect = useCallback(() => { localStorage.removeItem(KEY); setKey(null); setPhoneSeen(false) }, [])

  useEffect(() => {
    if (!key) return
    let socket
    let retry
    let closed = false
    const seen = new Set()
    let last = { text: '', at: 0 }

    const enter = async (text) => {
      // The camera may still be on the same barcode
      if (text === last.text && Date.now() - last.at < 2000) return
      try {
        if (!await typeScan(text)) errorTone()
      } catch (error) {
        report({ error: error.message })
        errorTone()
      }
      last = { text, at: Date.now() }
    }

    const open = () => {
      const params = new URLSearchParams({ token: localStorage.getItem('zylo_token') ?? '', key })
      socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/scanner?${params}`)
      socket.onopen = () => setOnline(true)
      socket.onmessage = (event) => {
        const { id, text } = JSON.parse(event.data)
        localStorage.setItem(KEY, key)
        setPhoneSeen(true)
        if (!id) return // the phone only opened its page
        socket.send(JSON.stringify({ got: id }))
        if (seen.has(id)) return
        seen.add(id)
        queue.current = queue.current.then(() => enter(text))
      }
      socket.onclose = ({ code }) => {
        if (closed) return
        setOnline(false)
        if (code === 4403) disconnect() // the key is too old or belongs to another librarian
        else if (code !== 4401) retry = setTimeout(open, 2000)
      }
    }
    // With the desk open in two tabs, the one used last gets the barcodes
    const here = () => { if (socket.readyState === WebSocket.OPEN) socket.send('{"here":true}') }

    open()
    window.addEventListener('focus', here)
    return () => {
      closed = true
      clearTimeout(retry)
      window.removeEventListener('focus', here)
      socket.close()
      setOnline(false)
    }
  }, [key, report, disconnect])

  return { key, online: online && !!key, phoneSeen, connect: setKey, disconnect }
}
