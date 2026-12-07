import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // In development the browser calls /api on this server and Vite forwards it to FastAPI.
    // In production Nginx does the same job.
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
})
