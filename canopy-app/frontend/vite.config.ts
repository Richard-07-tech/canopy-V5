import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  root: '.',
  envDir: '.',
  server: {
    port: 5179,
    strictPort: true,
    proxy: {
      '/health': { target: 'http://127.0.0.1:8011', changeOrigin: true },
      '/agb': { target: 'http://127.0.0.1:8011', changeOrigin: true },
      '/states': { target: 'http://127.0.0.1:8011', changeOrigin: true },
      '/coverage': { target: 'http://127.0.0.1:8011', changeOrigin: true },
      '/tiles': { target: 'http://127.0.0.1:8011', changeOrigin: true },
      '/meta': { target: 'http://127.0.0.1:8011', changeOrigin: true },
      '/regions': { target: 'http://127.0.0.1:8011', changeOrigin: true },
      '/stats': { target: 'http://127.0.0.1:8011', changeOrigin: true },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
  plugins: [
    react(),
    tailwindcss(),
  ],
})
