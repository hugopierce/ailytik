import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  // The API only accepts its own origin, so set AILYTIK_PUBLIC_URL=http://localhost:5173 for `npm run dev`.
  server: { proxy: { '/api': 'http://localhost:8080' } },
})
