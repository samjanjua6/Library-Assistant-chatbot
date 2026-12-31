import { useEffect, useRef } from 'react'
import { said, t } from '../lib/language'
import { Button } from './ui'

export default function ConfirmModal({ isOpen, onClose, onConfirm, title, message, confirmText = t('Confirm') }) {
  const dialog = useRef(null)
  useEffect(() => {
    if (isOpen) dialog.current.showModal()
  }, [isOpen])

  if (!isOpen) return null
  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="confirm-title" className="m-auto w-[min(26rem,calc(100vw-2rem))] rounded-xl border border-line bg-card text-ink p-6 shadow-xl">
      <h2 id="confirm-title" className="text-lg font-semibold">{said(title)}</h2>
      <p className="mt-2 text-sm text-muted">{said(message)}</p>
      <div className="mt-6 flex justify-end gap-2">
        <Button onClick={onClose}>{t('Cancel')}</Button>
        <Button look="main" onClick={() => { onConfirm(); onClose() }}>{confirmText}</Button>
      </div>
    </dialog>
  )
}
