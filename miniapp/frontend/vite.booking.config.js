import { defineConfig } from 'vite'

// The living sky of Zarya's site as one file beside the Mini App's build: dist/booking-sky.js (miniapp/backend/app.py serves it)
export default defineConfig({
  build: {
    outDir: 'dist',
    emptyOutDir: false,
    copyPublicDir: false,
    lib: { entry: 'src/booking-site/sky.js', formats: ['es'], fileName: () => 'booking-sky.js' },
  },
})
