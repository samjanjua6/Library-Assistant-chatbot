import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'
import { SessionProvider } from './lib/session'
import { ThemeProvider } from './contexts/ThemeContext.jsx'

// Google sends people back with their sign-in in the address. Keep it and clean the address.
const googleToken = new URLSearchParams(window.location.search).get('token')
if (googleToken) {
  localStorage.setItem('zylo_token', googleToken)
  window.history.replaceState(null, '', '/')
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <ThemeProvider>
      <SessionProvider>
        <App />
      </SessionProvider>
    </ThemeProvider>
  </StrictMode>
)
