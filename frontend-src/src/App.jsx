import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import Layout from './components/Layout'
import { Button, Spinner } from './components/ui'
import { t } from './lib/language'
import { useSession } from './lib/session'
import AuthPage from './pages/AuthPage'
import BooksPage from './pages/BooksPage'
import ChatPage from './pages/ChatPage'
import DashboardPage from './pages/DashboardPage'
import DeskPage from './pages/DeskPage'
import LandingPage from './pages/LandingPage'
import ScannerPage from './pages/ScannerPage'

function Waiting() {
  const { error, signOut } = useSession()
  return (
    <div className="min-h-dvh flex flex-col items-center justify-center gap-4 p-6 text-center">
      {error ? (
        <>
          <p>{error}</p>
          <div className="flex gap-2">
            <Button look="main" onClick={() => window.location.reload()}>{t('Try again')}</Button>
            <Button onClick={() => signOut()}>{t('Sign out')}</Button>
          </div>
        </>
      ) : <Spinner />}
    </div>
  )
}

/** Visitors see the welcome page. Librarians start at the desk and members at their books. */
function Home() {
  const { token, user } = useSession()
  if (!token) return <LandingPage />
  if (!user) return <Waiting />
  return <Navigate to={user.is_admin ? '/desk' : '/dashboard'} replace />
}

function SignedIn() {
  const { token, user } = useSession()
  const location = useLocation()
  if (!token) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />
  return user ? <Layout /> : <Waiting />
}

function Librarians() {
  return useSession().user.is_admin ? <Outlet /> : <Navigate to="/dashboard" replace />
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/login" element={<AuthPage />} />
        <Route path="/scanner" element={<ScannerPage />} />
        <Route element={<SignedIn />}>
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="/books" element={<BooksPage />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route element={<Librarians />}>
            <Route path="/desk" element={<DeskPage />} />
            <Route path="/admin" element={<Navigate to="/desk?tab=settings" replace />} />
          </Route>
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  )
}
