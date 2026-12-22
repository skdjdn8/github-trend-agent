import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  timeout: 30000,
  fullyParallel: false,
  use: {
    baseURL: 'http://localhost:5173',
    viewport: { width: 1280, height: 800 },
  },
  // 自动拉起后端 + 前端；若已在运行则复用（reuseExistingServer）
  webServer: [
    {
      command: 'python -m uvicorn app:app --host 127.0.0.1 --port 8000',
      url: 'http://127.0.0.1:8000/healthz',
      cwd: '..',
      reuseExistingServer: true,
      timeout: 60000,
    },
    {
      command: 'npm run dev',
      url: 'http://localhost:5173',
      reuseExistingServer: true,
      timeout: 60000,
    },
  ],
})
