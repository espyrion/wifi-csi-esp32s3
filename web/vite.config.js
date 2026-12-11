import { defineConfig } from 'vite';
import editor from '@animatorkit/editor/vite';

// Dev: страница на 5173, данные (SSE, /state, /meta, /api) проксируются
// в python-сервер demo_web.py. Прод: собирается в web/dist и отдаётся тем же
// python-сервером через --web-dir.
export default defineConfig({
  plugins: [editor()],
  server: {
    port: 5173,
    proxy: {
      '/events': { target: 'http://127.0.0.1:8765', changeOrigin: true, ws: false, timeout: 0 },
      '/state': 'http://127.0.0.1:8765',
      '/meta': 'http://127.0.0.1:8765',
      '/health': 'http://127.0.0.1:8765',
      '/api': 'http://127.0.0.1:8765',
    },
  },
  build: { outDir: 'dist', emptyOutDir: true },
});
