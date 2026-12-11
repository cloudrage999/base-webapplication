import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'node:path'

export default defineConfig({
  base: '/static/',
  plugins: [react()],
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    rollupOptions: {
      output: {
        // Stable vendor chunks: they are downloaded in parallel with the app code and stay cached across releases
        // (the app chunk changes with every hotfix, react / query / radix almost never do).
        manualChunks(id: string) {
          if (!id.includes('node_modules')) return undefined
          if (/node_modules\/(react|react-dom|scheduler)\//.test(id)) return 'vendor-react'
          if (id.includes('@tanstack')) return 'vendor-query'
          if (id.includes('@radix-ui')) return 'vendor-radix'
          if (/node_modules\/(three|postprocessing|three-stdlib|n8ao)\//.test(id)) return 'vendor-three'   // the 3D engine: big, rarely changes, cached across releases
          return undefined
        },
      },
    },
    // No filename hashing changes needed on nginx's side: nginx.conf's
    // /static/ cache-control (max-age=3600) already assumes non-hashed,
    // occasionally-stale filenames are acceptable for this deploy -- Vite
    // hashes by default, which is actually STRICTLY better (a new build
    // can never collide with a cached old one under the same filename),
    // so no config change is required there either.
  },
  server: {
    // Local dev only (npm run dev): proxy API/WS calls to the real
    // backend container so you don't need nginx running to develop.
    // Not used in the production build/docker path at all.
    proxy: {
      '/api': { target: 'http://localhost:8000', changeOrigin: true },
      '/ws': { target: 'ws://localhost:8000', ws: true, changeOrigin: true },
    },
  },
})
