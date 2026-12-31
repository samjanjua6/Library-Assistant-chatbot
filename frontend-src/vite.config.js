import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  // Proxy API calls to FastAPI during development
  server: {
    proxy: {
      '/login':   'http://localhost:8000',
      '/signup':  'http://localhost:8000',
      '/users':   'http://localhost:8000',
      '/ws':      { target: 'ws://localhost:8000', ws: true },
    },
  },
  build: {
    // Browsers since the end of 2023. For older ones the build would replace :dir(rtl) with a guess by language
    cssTarget: ['chrome120', 'edge120', 'firefox121', 'safari17'],
    outDir: '../frontend/dist',
    emptyOutDir: true,
  },
})
