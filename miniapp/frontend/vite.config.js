import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    host: true,
    allowedHosts: true,
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
  preview: {
    port: 5173,
    host: true,
    allowedHosts: true,
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    // the Docker image gets public/ as its own layer (see Dockerfile), so the image build skips the copy
    copyPublicDir: !process.env.SKIP_PUBLIC_COPY,
    rollupOptions: {
      // two pages from one build: the Telegram Mini App and the Atelier dashboard (atelier.heylark.dev)
      input: { main: 'index.html', atelier: 'atelier.html' },
      output: {
        manualChunks: {
          'react-vendor': ['react', 'react-dom'],
          'icons': ['lucide-react', '@phosphor-icons/react'],
        },
      },
    },
  },
})
