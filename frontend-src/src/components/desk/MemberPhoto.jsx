import { useEffect, useRef, useState } from 'react'
import { request } from '../../lib/api'
import { t } from '../../lib/language'
import { Button } from '../ui'

/** The member's photo, so the librarian can see who is at the desk. With onChange it can be replaced. */
export default function MemberPhoto({ desk, member, onChange, report }) {
  const [url, setUrl] = useState(null)
  const [busy, setBusy] = useState(false)
  const picker = useRef(null)
  const path = `${desk}/members/${member.id}/photo`

  // Pictures need the sign-in too, so they are loaded here and not by an address in <img>
  useEffect(() => {
    if (!member.photo) return
    let current = true
    let loaded
    request(path).then((res) => res.blob()).then((blob) => {
      if (!current) return
      loaded = URL.createObjectURL(blob)
      setUrl(loaded)
    }).catch(() => {}) // the account is still useful without the photo
    return () => {
      current = false
      setUrl(null)
      if (loaded) URL.revokeObjectURL(loaded)
    }
  }, [path, member.photo])

  const change = async (options, message) => {
    setBusy(true)
    try {
      onChange(await (await request(path, options)).json())
      report({ message })
    } catch (error) {
      report({ error: error.message })
    } finally {
      setBusy(false)
    }
  }

  const upload = (event) => {
    const [file] = event.target.files
    event.target.value = '' // so that the same file can be chosen again
    if (!file) return
    const body = new FormData()
    body.append('photo', file)
    change({ method: 'PUT', body }, 'Saved the photo.')
  }

  if (!member.photo && !onChange) return null
  return (
    <div className="flex items-end gap-3 mb-4">
      {url
        ? <img src={url} alt={t('Photo of {name}', { name: member.full_name || member.username })} className="w-24 h-32 object-cover rounded-lg border border-line" />
        : <div className="w-24 h-32 rounded-lg border border-dashed border-line flex items-center justify-center text-xs text-muted">{t(member.photo ? 'Loading' : 'No photo')}</div>}
      {onChange && (
        <div className="flex flex-wrap gap-2">
          <input ref={picker} type="file" accept="image/jpeg,image/png,image/webp" aria-label={t('Choose a photo')} className="hidden" onChange={upload} />
          <Button small disabled={busy} onClick={() => picker.current.click()}>{member.photo ? 'Change photo' : 'Add photo'}</Button>
          {member.photo && <Button small disabled={busy} onClick={() => change({ method: 'DELETE' }, 'Removed the photo.')}>Remove</Button>}
        </div>
      )}
    </div>
  )
}
