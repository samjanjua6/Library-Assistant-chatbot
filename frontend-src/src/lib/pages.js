import { useCallback, useEffect, useRef, useState } from 'react'
import { getJson } from './api'

const lastPage = (total, size) => Math.max(1, Math.ceil(total / size))

/** A long list that is already here, shown page by page. */
export function usePages(items, size) {
  const [chosen, setChosen] = useState(1)
  const page = Math.min(chosen, lastPage(items.length, size)) // the list may have become shorter
  return {
    shown: items.slice((page - 1) * size, page * size),
    pager: { page, size, total: items.length, onPage: setChosen },
  }
}

/**
 * A long list that the server sends page by page. The answer has a "total". Another path starts at page 1 again.
 * Without a path nothing is loaded. onError must stay the same function.
 */
export function useServerPages(path, size, onError) {
  const [at, setAt] = useState({ path, page: 1 })
  const [answer, setAnswer] = useState(null) // { path, data }
  const page = at.path === path ? at.page : 1

  const newest = useRef(0) // slow answers to earlier questions are ignored
  const load = useCallback(async () => {
    if (!path) return
    const mine = ++newest.current
    try {
      const data = await getJson(`${path}${path.includes('?') ? '&' : '?'}skip=${(page - 1) * size}&limit=${size}`)
      if (mine !== newest.current) return
      const last = lastPage(data.total, size)
      if (page > last) setAt({ path, page: last }) // the list has become shorter
      else setAnswer({ path, data })
    } catch (error) {
      if (mine !== newest.current) return
      setAnswer((old) => (old?.path === path ? old : null))
      onError(error)
    }
  }, [path, page, size, onError])

  const latestLoad = useRef(load)
  useEffect(() => {
    latestLoad.current = load
    load()
    return () => { newest.current++ }
  }, [load])

  return {
    data: answer?.data ?? null,
    reload: useCallback(() => latestLoad.current(), []),
    pager: { page, size, total: answer?.data.total ?? 0, onPage: (next) => setAt({ path, page: next }) },
  }
}
