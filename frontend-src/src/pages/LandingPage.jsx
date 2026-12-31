import { Link } from 'react-router-dom'
import { Brand, LanguageButton, ThemeButton } from '../components/Layout'
import { t } from '../lib/language'

const STEPS = [
  ['Find a book', 'Search by title, author or subject, and see at once if a copy is free. If every copy is out, reserve the next one.'],
  ['Collect it at the desk', 'Bring your library card. The librarian issues the book and tells you when it is due.'],
  ['Keep an eye on it', 'See your due dates here and renew online. Return the book at the desk.'],
]
const STAMPS = [['12 SEP', '-rotate-2'], ['03 OCT', 'rotate-1'], ['21 OCT', '-rotate-1'], ['14 NOV', 'rotate-2 text-bad']]

export default function LandingPage() {
  const linkClass = 'inline-block rounded-lg border px-5 py-3 text-sm font-semibold transition-colors'
  return (
    <div className="min-h-dvh">
      <header className="max-w-5xl mx-auto px-5 py-4 flex items-center justify-between">
        <Brand />
        <div className="flex items-center gap-1">
          <LanguageButton />
          <ThemeButton />
          <Link to="/login" className="px-3 py-2 rounded-lg text-sm font-semibold text-brand hover:bg-brand-soft">{t('Sign in')}</Link>
        </div>
      </header>

      <main className="max-w-5xl mx-auto px-5">
        <section className="py-12 sm:py-20 grid md:grid-cols-[1fr_auto] gap-12 items-center">
          <div>
            <h1 className="text-4xl sm:text-5xl font-bold tracking-tight leading-tight rtl:tracking-normal rtl:leading-normal">{t('Find your next book before you visit')}</h1>
            <p className="mt-5 text-lg text-muted max-w-xl">
              {t('Search the library, reserve a copy, and always know when your books are due. If you are not sure what to read, ask the assistant.')}
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link to="/login" className={`${linkClass} bg-brand hover:bg-brand-dark text-on-brand border-transparent`}>{t('Sign in')}</Link>
              <Link to="/login?new=1" className={`${linkClass} bg-card hover:bg-soft border-line`}>{t('Create an account')}</Link>
            </div>
          </div>
          {/* The slip that is glued into library books */}
          <div aria-hidden className="hidden md:block w-56 rotate-3 rounded-md border border-line bg-card p-5 shadow-lg">
            <p className="text-center text-sm font-bold tracking-widest rtl:tracking-normal border-b-2 border-ink pb-2">{t('DATE DUE')}</p>
            {STAMPS.map(([date, look]) => (
              <p key={date} dir="ltr" className="border-b border-line py-2.5 text-center font-mono text-lg font-bold text-brand">
                <span className={`inline-block ${look}`}>{date}</span>
              </p>
            ))}
            <p className="border-b border-line h-11" />
            <p className="border-b border-line h-11" />
          </div>
        </section>

        <section className="py-10 border-t border-line">
          <h2 className="text-xl font-bold">{t('How borrowing works')}</h2>
          <ol className="mt-6 grid sm:grid-cols-3 gap-8">
            {STEPS.map(([title, text], i) => (
              <li key={title}>
                <span className="grid place-items-center w-8 h-8 rounded-full bg-brand-soft text-brand text-sm font-bold">{i + 1}</span>
                <h3 className="mt-3 font-semibold">{t(title)}</h3>
                <p className="mt-1 text-sm text-muted leading-relaxed">{t(text)}</p>
              </li>
            ))}
          </ol>
        </section>
      </main>
    </div>
  )
}
