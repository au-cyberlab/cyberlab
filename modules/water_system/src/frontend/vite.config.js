import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'


// https://vite.dev/config/
export default defineConfig({
  server: {
    host: '0.0.0.0',
    port: 5173, 
    proxy: {
      '/api': 'http://backend:5000',
      '/power-system-host': 'http://backend:5000',
    }
  },
  plugins: [
    vue(),
    tailwindcss(),
  ],
})
