import { day } from './api'
import URDU from './urdu'

/** One choice for every page, so that nothing changes place on the way from one page to another. */
const urdu = localStorage.getItem('zylo_language') === 'ur'
export const isUrdu = () => urdu

/** Everything on screen is written anew, so the page is loaded again. The chat and the search stay. */
export function switchLanguage() {
  localStorage.setItem('zylo_language', urdu ? 'en' : 'ur')
  location.reload()
}

// Keeps an English title in an Urdu sentence (or the other way round) from mixing up the word order
const isolate = (value) => (typeof value === 'string' ? `\u2068${value}\u2069` : value)

/** The text in the chosen language. {name} is replaced with a value. */
export const t = (text, values = {}) =>
  ((urdu && URDU[text]) || text).replace(/\{(\w+)\}/g, (_, name) => isolate(values[name]))

/** A status such as "on_loan" or "paid", as it is shown to people. */
export const status = (word) => {
  const text = String(word).replace('_', ' ')
  return t(text.charAt(0).toUpperCase() + text.slice(1))
}

const NUMBER = '[\\d,]+'
const SHAPES = { count: NUMBER, first: NUMBER, last: NUMBER, total: NUMBER, date: '\\d.*' }
const fixedLength = (text) => text.replace(/\{\w+\}/g, '').length
// The text with the most words of its own first: "Returned '{title}' ({number})." before "Returned {date}"
const patterns = Object.keys(URDU).filter((text) => text.includes('{')).sort((a, b) => fixedLength(b) - fixedLength(a)).map((text) => [
  text, new RegExp(`^${text.replace(/[.*+?^$()|[\]\\]/g, '\\$&').replace(/\{(\w+)\}/g, (_, name) => `(?<${name}>${SHAPES[name] ?? '.+'})`)}$`),
])
const VALUES = {
  word: status,
  note: (text) => said(text),
  date: (text) => (Number.isNaN(Date.parse(`${text} UTC`)) ? text : day(new Date(`${text} UTC`).toISOString())),
}

/** A text that is known in English, such as a message of the server. Anything else stays as it is. */
export function said(message) {
  if (!urdu || typeof message !== 'string') return message
  if (URDU[message]) return t(message)
  for (const [text, pattern] of patterns) {
    const found = message.match(pattern)
    if (found) {
      return t(text, Object.fromEntries(Object.entries(found.groups).map(([name, value]) => [name, (VALUES[name] ?? String)(value)])))
    }
  }
  return message
}
