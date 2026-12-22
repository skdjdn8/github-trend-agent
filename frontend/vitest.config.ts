import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  test: {
    // 只跑 src 下的单测/组件测试；e2e/ 由 Playwright 单独负责（test:e2e）
    include: ['src/**/*.{test,spec}.{ts,js}'],
  },
})
