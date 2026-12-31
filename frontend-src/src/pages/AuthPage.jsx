import { useEffect, useState } from 'react'
import { Navigate, useLocation, useSearchParams } from 'react-router-dom'
import { Brand, LanguageButton, ThemeButton } from '../components/Layout'
import { Button, Field, Notice, inputClass } from '../components/ui'
import { apiPost } from '../lib/api'
import { t } from '../lib/language'
import { useSession } from '../lib/session'

const GoogleLogo = () => (
  <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
    <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
    <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
    <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
    <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
  </svg>
)

export default function AuthPage() {
  const { token, site, signIn } = useSession()
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const isNew = params.has('new')
  const title = t(isNew ? 'Create an account' : 'Sign in')
  useEffect(() => { document.title = `${title} · ${site.library}` }, [title, site.library])

  if (token) return <Navigate to={location.state?.from ?? '/'} replace />

  const submit = async (event) => {
    event.preventDefault()
    const { username, email, password } = Object.fromEntries(new FormData(event.currentTarget))
    setBusy(true)
    setError('')
    try {
      if (isNew) await apiPost('/signup', { username: username.trim(), email: email.trim(), password })
      signIn(await apiPost('/login', { username_or_email: username.trim(), password }))
    } catch (e) {
      setError(e.message === 'Invalid credentials' ? t('The username or password is not right.') : e.message)
      setBusy(false)
    }
  }

  return (
    <div className="min-h-dvh flex flex-col">
      <header className="flex items-center justify-between px-5 py-4"><Brand /><div className="flex items-center"><LanguageButton /><ThemeButton /></div></header>
      <main className="flex-1 flex items-start sm:items-center justify-center px-4 pb-16">
        <div className="w-full max-w-sm bg-card border border-line rounded-xl p-6 sm:p-8">
          <h1 className="text-2xl font-bold mb-5">{title}</h1>
          <div role="alert" className="mb-5 empty:hidden">
            {error ? <Notice tone="bad">{error}</Notice>
              : params.has('google') ? <Notice tone="bad">{t('Signing in with Google did not work. Please try again.')}</Notice>
              : params.has('expired') && !isNew && <Notice>{t('You were signed out because some time has passed. Please sign in again.')}</Notice>}
          </div>
          <form key={isNew} onSubmit={submit} className="space-y-4">
            <Field label={t(isNew ? 'Username' : 'Username or email')}>
              <input name="username" className={inputClass} autoComplete="username" required minLength={3} maxLength={isNew ? 50 : 255} autoFocus />
            </Field>
            {isNew && (
              <Field label={t('Email')} hint={t('For messages about your books.')}>
                <input name="email" type="email" dir="ltr" className={inputClass} autoComplete="email" required maxLength={255} />
              </Field>
            )}
            <Field label={t('Password')} hint={isNew ? t('At least 6 characters.') : undefined}>
              <input name="password" type="password" className={inputClass} autoComplete={isNew ? 'new-password' : 'current-password'} required minLength={6} maxLength={128} />
            </Field>
            <Button type="submit" look="main" className="w-full" disabled={busy}>{busy ? t('One moment…') : title}</Button>
          </form>
          {site.google_sign_in && (
            <Button className="w-full mt-3" onClick={() => window.location.assign('/auth/google/login')}><GoogleLogo /> {t('Continue with Google')}</Button>
          )}
          <p className="mt-6 text-sm text-muted text-center">
            {t(isNew ? 'Already have an account?' : 'New to the library?')}{' '}
            <button type="button" className="font-semibold text-brand hover:underline" onClick={() => { setError(''); setParams(isNew ? {} : { new: 1 }) }}>
              {t(isNew ? 'Sign in' : 'Create an account')}
            </button>
          </p>
        </div>
      </main>
    </div>
  )
}
