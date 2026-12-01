import { createReadStream, existsSync, rmSync } from 'node:fs';
import { resolve } from 'node:path';
import { loadEnv } from 'vite';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, __dirname, 'VITE_');
  // Dev reads published data through a same-origin proxy; builds use the public URL.
  // VITE_DATA_BASE_URL overrides either.
  const dataUrl =
    (process.env.VITE_DATA_BASE_URL ?? env.VITE_DATA_BASE_URL ?? '').trim() ||
    (command === 'build' ? 'https://data.chewing.dxli.dev' : '/live-data');

  return {
    define: { 'import.meta.env.VITE_DATA_BASE_URL': JSON.stringify(dataUrl) },
    server: {
      proxy: {
        '/live-data': {
          target: 'https://data.chewing.dxli.dev',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/live-data/, ''),
        },
      },
    },
    build: {
      rollupOptions: {
        output: {
          manualChunks: {
            leaflet: ['leaflet'],
            vendor: ['react', 'react-dom', 'lucide-react'],
          },
        },
      },
    },
    plugins: [
      react(),
      {
        // Explicit opt-in local preview of an independently validated metric index.
        // No production URLs or deployed artifacts are changed.
        name: 'local-arrival-index-preview',
        apply: 'serve',
        configureServer(server) {
          const local = process.env.CD_LOCAL_ARRIVAL_INDEX;
          if (!local) return;
          const path = resolve(local);
          server.middlewares.use((req, res, next) => {
            if (req.url?.split('?')[0] !== '/live-data/metrics_arrivals.json' || !existsSync(path)) return next();
            res.setHeader('Content-Type', 'application/json');
            res.setHeader('Cache-Control', 'no-store');
            createReadStream(path).pipe(res);
          });
        },
      },
      {
        // A local preview dataset in public/data must never reach a deployable build.
        name: 'exclude-local-data',
        apply: 'build',
        closeBundle() {
          rmSync(resolve(__dirname, 'dist/data'), { recursive: true, force: true });
        },
      },
    ],
    test: {
      environment: 'node',
      include: ['src/**/*.test.ts', 'src/**/*.test.tsx'],
    },
  };
});
