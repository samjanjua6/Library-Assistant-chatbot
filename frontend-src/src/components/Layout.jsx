import {
  ArrowLeftRight, BarChart3, BookMarked, BookOpen, ClipboardCheck, LogOut, MessageCircle, Moon, Printer,
  Search, Settings, Sun, Users,
} from 'lucide-react'
import { Link, Outlet, useLocation } from 'react-router-dom'
import { useTheme } from '../contexts/ThemeContext'
import { isUrdu, switchLanguage, t } from '../lib/language'
import { useSession } from '../lib/session'

const MEMBER = [
  { to: '/dashboard', label: 'My books', icon: BookMarked },
  { to: '/books', label: 'Find books', icon: Search },
  { to: '/chat', label: 'Assistant', icon: MessageCircle },
]
export const DESK = [
  { tab: 'circulation', label: 'Issue & return', icon: ArrowLeftRight },
  { tab: 'books', label: 'Books', icon: BookOpen },
  { tab: 'members', label: 'Members', icon: Users },
  { tab: 'reports', label: 'Reports', icon: BarChart3 },
  { tab: 'stocktake', label: 'Stocktaking', icon: ClipboardCheck },
  { tab: 'printing', label: 'Printing', icon: Printer },
  { tab: 'settings', label: 'Settings', icon: Settings },
].map((item) => ({ ...item, to: `/desk?tab=${item.tab}` }))

/** An open book in an arched wall niche. The files for print and other uses are in /branding. */
const Logo = (props) => (
  <svg viewBox="7 3 50 58" aria-hidden {...props}>
    <path className="fill-brand" d="M32 3L47.5 11.6C54 15.4 57 20.5 57 28V56Q57 61 52 61H12Q7 61 7 56V28C7 20.5 10 15.4 16.5 11.6Z" />
    <path className="fill-on-brand" d="M30.7 53.2C26.4 49.8 20.6 48.8 14.4 49.6V31.6C20.6 30.6 26.4 31.7 30.7 35.2ZM33.3 53.2C37.6 49.8 43.4 48.8 49.6 49.6V31.6C43.4 30.6 37.6 31.7 33.3 35.2Z" />
    <path className="fill-gold" d="M32 13.6L37.6 19.2L32 24.8L26.4 19.2Z" />
  </svg>
)

export function Brand() {
  const { site } = useSession()
  return (
    <Link to="/" className="flex items-center gap-2.5 font-bold text-lg rounded-lg">
      <Logo className="h-10 shrink-0" />
      {site.library}
    </Link>
  )
}

export function ThemeButton({ className = '' }) {
  const { theme, toggle } = useTheme()
  const label = t(theme === 'dark' ? 'Light colours' : 'Dark colours')
  const Icon = theme === 'dark' ? Sun : Moon
  return (
    <button type="button" onClick={toggle} title={label} aria-label={label} className={`p-2.5 rounded-lg text-muted hover:bg-soft hover:text-ink ${className}`}>
      <Icon size={18} />
    </button>
  )
}

/** Named in the language it switches to, for those who cannot read the present one. */
export function LanguageButton() {
  return (
    <button type="button" onClick={switchLanguage} lang={isUrdu() ? 'en' : 'ur'} className="px-2.5 py-2 rounded-lg text-sm font-semibold text-muted hover:bg-soft hover:text-ink">
      {isUrdu() ? 'English' : 'اردو'}
    </button>
  )
}

function MenuLink({ to, label, icon: Icon, active }) {
  return (
    <Link
      to={to}
      aria-current={active ? 'page' : undefined}
      className={`flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium ${
        active ? 'bg-brand-soft text-brand' : 'text-muted hover:bg-soft hover:text-ink'}`}
    >
      <Icon size={18} aria-hidden /> {t(label)}
    </Link>
  )
}

/** The menu beside every page. On phones it is a bar at the bottom. */
export default function Layout() {
  const { user, signOut } = useSession()
  const location = useLocation()
  const deskTab = location.pathname === '/desk' && (new URLSearchParams(location.search).get('tab') || 'circulation')
  const isActive = (item) => (item.tab ? deskTab === item.tab : location.pathname === item.to)
  const phoneItems = user.is_admin ? [{ to: '/desk', label: 'Desk', icon: ArrowLeftRight }, ...MEMBER] : MEMBER

  const account = (
    <>
      <span dir="ltr" className="text-sm font-medium truncate flex-1 min-w-0 rtl:text-right">{user.username}</span>
      <LanguageButton />
      <ThemeButton />
      <button type="button" onClick={() => signOut()} title={t('Sign out')} aria-label={t('Sign out')} className="p-2.5 rounded-lg text-muted hover:bg-soft hover:text-ink">
        <LogOut size={18} />
      </button>
    </>
  )

  return (
    <div className="h-dvh flex">
      <aside className="hidden lg:flex flex-col w-60 shrink-0 bg-card border-e border-line p-4 overflow-y-auto">
        <Brand />
        <nav className="flex-1 mt-6 space-y-6">
          {user.is_admin && (
            <div className="space-y-0.5">
              <h2 className="px-3 mb-1.5 text-xs font-semibold text-muted">{t('Librarian desk')}</h2>
              {DESK.map((item) => <MenuLink key={item.tab} {...item} active={isActive(item)} />)}
            </div>
          )}
          <div className="space-y-0.5">
            {user.is_admin && <h2 className="px-3 mb-1.5 text-xs font-semibold text-muted">{t('As a member')}</h2>}
            {MEMBER.map((item) => <MenuLink key={item.to} {...item} active={isActive(item)} />)}
          </div>
        </nav>
        <div className="flex items-center pt-3 mt-4 ps-3 border-t border-line">{account}</div>
      </aside>

      <div className="flex-1 min-w-0 flex flex-col">
        <header className="lg:hidden flex items-center justify-between gap-3 bg-card border-b border-line ps-4 pe-2 py-2">
          <Brand />
          <div className="flex items-center min-w-0">{account}</div>
        </header>
        <main className="flex-1 min-h-0 overflow-y-auto"><Outlet /></main>
        <nav className="lg:hidden grid grid-flow-col auto-cols-fr bg-card border-t border-line pb-[env(safe-area-inset-bottom)]">
          {phoneItems.map(({ to, label, icon: Icon }) => {
            const active = location.pathname === to
            return (
              <Link key={to} to={to} aria-current={active ? 'page' : undefined} className={`flex flex-col items-center gap-1 py-2 text-xs font-medium ${active ? 'text-brand' : 'text-muted'}`}>
                <Icon size={20} aria-hidden /> {t(label)}
              </Link>
            )
          })}
        </nav>
      </div>
    </div>
  )
}
