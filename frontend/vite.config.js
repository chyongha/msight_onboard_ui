import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// dev server only (npm run dev). The built UI (npm run build -> dist/) is served
// by the backend on BACKEND_PORT instead.
export default defineConfig({
  plugins: [vue()],
  server: {
    port: Number(process.env.FRONTEND_PORT) || 3000,
    host: process.env.FRONTEND_HOST || 'localhost', // 0.0.0.0 = reachable from other devices
  },
})
