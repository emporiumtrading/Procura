import path from 'path';
import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode, command }) => {
  const env = loadEnv(mode, '.', '');
  if (command === 'build') {
    if (env.VITE_E2E_TEST_MODE || env.NODE_ENV === 'development') {
      throw new Error('Test identity and development mode are forbidden in release builds');
    }
    if (!env.VITE_SUPABASE_URL?.startsWith('https://') || !env.VITE_SUPABASE_ANON_KEY) {
      throw new Error('Missing public Supabase configuration');
    }
    const allowed = ['/api', 'https://procura-backend-ozd2.onrender.com/api'];
    if (!allowed.includes(env.VITE_API_URL) || (env.VERCEL && env.VITE_API_URL === '/api')) {
      throw new Error('Set VITE_API_URL to an approved API origin');
    }
  }
  return {
    preview: {
      proxy: {
        '/api/health': { target: 'http://localhost:8001', rewrite: () => '/health' },
        '/api': 'http://localhost:8001',
      },
    },
    server: {
      proxy: { '/api': 'http://localhost:8001' },
      port: 3000,
      host: '0.0.0.0',
    },
    plugins: [react()],
    // API keys must NOT be bundled into client-side code.
    // Use VITE_* prefixed env vars for public config only (e.g. Supabase URL).
    define: {},
    resolve: {
      alias: {
        '@': path.resolve(__dirname, '.'),
      },
    },
    build: {
      rollupOptions: {
        output: {
          manualChunks: {
            vendor: ['react', 'react-dom', 'react-router-dom'],
            supabase: ['@supabase/supabase-js'],
            icons: ['lucide-react'],
          },
        },
      },
    },
  };
});
