import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发期：Vite 跑在 5173，/api 代理到后端 8100
// 生产期：npm run build 产物在 dist，由后端 main.py 挂载
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8100',
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
})
