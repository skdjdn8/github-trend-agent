import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [vue()],
  server: {
    proxy: {
      // 前端 fetch('/api/...') 与 '/healthz' 转发到本地 FastAPI 服务
      '/api': 'http://127.0.0.1:8000',
      '/healthz': 'http://127.0.0.1:8000',
    },
  },
  build: {
    rollupOptions: {
      output: {
        // echarts + zrender 单独拆成 vendor chunk(配合 TrendChart 的动态 import,
        // 从首屏 entry 彻底移除 ~500KB 图表代码,且与业务代码分离缓存)
        manualChunks(id) {
          if (id.includes('node_modules/echarts') || id.includes('node_modules/zrender')) {
            return 'echarts'
          }
        },
      },
    },
  },
})
