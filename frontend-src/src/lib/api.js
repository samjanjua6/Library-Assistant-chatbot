import { isUrdu, said, t } from './language'

// Use the server's own explanation when it sent one
export async function errorMessage(res, fallback) {
  const { detail } = await res.json().catch(() => ({}))
  return said((Array.isArray(detail) ? detail[0]?.msg : detail) || fallback)
}

/** Request without a sign-in, for signing in and creating an account. */
export async function apiPost(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) throw new Error(await errorMessage(res, 'Something went wrong. Please try again.'))
  return res.json()
}

/** Signed-in request. Throws the server's explanation when something is refused. */
export async function request(path, { method = 'GET', body } = {}) {
  const headers = { Authorization: `Bearer ${localStorage.getItem('zylo_token')}` }
  const isFile = body instanceof FormData // the browser sets its own content type
  if (body && !isFile) headers['Content-Type'] = 'application/json'
  const res = await fetch(path, { method, headers, body: isFile ? body : body && JSON.stringify(body) })
    .catch(() => { throw new Error(t('The library cannot be reached. Check your internet connection and try again.')) })
  if (res.status === 401) {
    localStorage.removeItem('zylo_token')
    sessionStorage.removeItem('zylo_chat')
    window.location.assign('/login?expired=1')
  }
  if (!res.ok) {
    throw Object.assign(new Error(await errorMessage(res, 'Something went wrong. Please try again.')), { status: res.status })
  }
  return res
}

export const getJson = async (path) => (await request(path)).json()
export const sendJson = async (path, body = {}, method = 'POST') => (await request(path, { method, body })).json()

export async function download(path, filename) {
  const url = URL.createObjectURL(await (await request(path)).blob())
  const link = Object.assign(document.createElement('a'), { href: url, download: filename })
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

/** 13 Jan 2027. The library counts days in UTC, so this is the server's own date and not the browser's. */
export const day = (moment) => (moment
  ? new Date(moment.slice(0, 10)).toLocaleDateString(isUrdu() ? 'ur-PK-u-nu-latn' : 'en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
  : '')

/** Whole days from today until a date; negative when it has passed. */
export const daysUntil = (moment) =>
  Math.round((Date.parse(moment.slice(0, 10)) - Date.parse(new Date().toISOString().slice(0, 10))) / 86_400_000)

export const formatMoney = (currency, amount) =>
  `${currency} ${Number(amount).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).replace('.00', '')}`
