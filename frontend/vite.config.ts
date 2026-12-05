import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const nginxTarget = env.VITE_PROXY_API_TARGET || 'http://localhost:8000';
  const api1Target = env.VITE_PROXY_API1_TARGET || 'http://localhost:8002';
  const paymentTarget = env.VITE_PROXY_PAYMENT_TARGET || 'http://localhost:8001';

  const proxyConfig = {
    '/api-replica-1': {
      target: api1Target,
      changeOrigin: true,
      rewrite: (path: string) => path.replace(/^\/api-replica-1/, ''),
    },
    '/payment-api': {
      target: paymentTarget,
      changeOrigin: true,
      rewrite: (path: string) => path.replace(/^\/payment-api/, ''),
    },
    '/api': {
      target: nginxTarget,
      changeOrigin: true,
      rewrite: (path: string) => path.replace(/^\/api/, ''),
      headers: {
        Connection: 'close',
      },
    },
  };

  return {
    plugins: [react()],
    server: {
      port: 5173,
      host: '0.0.0.0',
      proxy: proxyConfig,
    },
    preview: {
      port: 4173,
      host: '0.0.0.0',
      proxy: proxyConfig,
    },
  };
});
