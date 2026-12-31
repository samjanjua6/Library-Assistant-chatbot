import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { getJson } from './api'

const SessionContext = createContext(null)
export const useSession = () => useContext(SessionContext)

/** Who is signed in, and what the library is called. */
export function SessionProvider({ children }) {
  const [token, setToken] = useState(() => localStorage.getItem('zylo_token'))
  const [user, setUser] = useState(null)
  const [error, setError] = useState('')
  const [site, setSite] = useState({ library: 'Kitabdar', google_sign_in: false })

  useEffect(() => {
    fetch('/api/library/site').then((res) => (res.ok ? res.json() : null)).then((data) => data && setSite(data)).catch(() => {})
  }, [])

  useEffect(() => {
    if (!token || user) return
    getJson('/users/me').then(setUser).catch((e) => setError(e.message))
  }, [token, user])

  const signIn = useCallback((data) => {
    localStorage.setItem('zylo_token', data.access_token)
    setError('')
    setUser(data.user)
    setToken(data.access_token)
  }, [])

  // Loading the page anew leaves nothing on screen for the next person at this computer
  const signOut = useCallback((to = '/') => {
    localStorage.removeItem('zylo_token')
    sessionStorage.removeItem('zylo_chat')
    window.location.assign(to)
  }, [])

  const value = useMemo(
    () => ({ token, user, error, site, signIn, signOut }), [token, user, error, site, signIn, signOut])
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}
