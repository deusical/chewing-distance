import { defineConfig, type Connect } from 'vite';
import react from '@vitejs/plugin-react';
import { fixtureData } from './e2e/support/fixture-data';

function middleware(root: string): Connect.NextHandleFunction {
  const files = fixtureData(root);
  return (req,res,next) => {
    const path = req.url?.split('?')[0] ?? '';
    if (!path.startsWith('/__fixture_data/')) return next();
    const content = files.get(path.slice('/__fixture_data/'.length));
    res.statusCode = content === undefined ? 404 : 200;
    res.setHeader('Content-Type','application/json; charset=utf-8');
    res.setHeader('Cache-Control','no-store');
    res.end(content ?? '{}');
  };
}

// Separate from production configuration: no live proxy or publication plugin.
export default defineConfig({
  publicDir: false,
  build: { outDir: 'dist-e2e' },
  plugins: [react(), {
    name: 'deterministic-browser-fixtures',
    configureServer(server) {
      server.middlewares.use(middleware(server.config.root));
    },
    configurePreviewServer(server) {
      server.middlewares.use(middleware(server.config.root));
    },
  }],
  define: { 'import.meta.env.VITE_DATA_BASE_URL': JSON.stringify('/__fixture_data') },
});
