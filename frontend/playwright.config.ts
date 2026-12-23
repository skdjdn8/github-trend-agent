import { defineConfig } from '@playwright/test'

// e2e 用的管理密钥:优先用外部已设置的值(复用已有后端时保持一致),否则用固定的 e2e-key
const E2E_ADMIN_KEY = process.env.ADMIN_API_KEY || 'e2e-key'

// e2e 后端环境:屏蔽本机可能存在的 GH_TOKEN / LLM_KEY,保证走确定的离线闭环
const backendEnv: Record<string, string> = Object.fromEntries(
  Object.entries(process.env).filter(
    ([k]) => !['GH_TOKEN', 'LLM_API_KEY', 'LLM_API_BASE'].includes(k) && process.env[k] !== undefined,
  ),
) as Record<string, string>
backendEnv.ADMIN_API_KEY = E2E_ADMIN_KEY

export default defineConfig({
  testDir: './e2e',
  timeout: 30000,
  fullyParallel: false,
  use: {
    baseURL: 'http://localhost:5173',
    viewport: { width: 1280, height: 800 },
    // 本机没下载 Playwright 浏览器时可用 PW_CHANNEL=msedge 走系统 Edge(CI 不设则用默认)
    channel: (process.env.PW_CHANNEL as 'msedge' | 'chrome' | undefined) || undefined,
  },
  // 自动拉起后端 + 前端；若已在运行则复用（reuseExistingServer）
  webServer: [
    {
      command: 'python -m uvicorn app:app --host 127.0.0.1 --port 8000',
      url: 'http://127.0.0.1:8000/healthz',
      cwd: '..',
      reuseExistingServer: true,
      timeout: 60000,
      env: backendEnv,
    },
    {
      command: 'npm run dev',
      url: 'http://localhost:5173',
      reuseExistingServer: true,
      timeout: 60000,
    },
  ],
})
