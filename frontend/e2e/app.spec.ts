import { test, expect } from '@playwright/test'

// 与 playwright.config.ts 保持一致:后端以该值作为 ADMIN_API_KEY
const ADMIN_KEY = process.env.ADMIN_API_KEY || 'e2e-key'

test('页面加载并渲染标题与头部', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveTitle(/GitHub 趋势 Agent/)
  await expect(page.getByRole('heading', { name: 'GitHub 趋势 Agent' })).toBeVisible()
})

test('未填密钥点「扫描数据」会被拦截并提示填密钥', async ({ page }) => {
  await page.goto('/')
  await page.evaluate(() => localStorage.removeItem('trend_agent_admin_key'))
  await page.reload()

  const scanBtn = page.getByRole('button', { name: /扫描数据|重新扫描/ })
  await scanBtn.waitFor({ state: 'visible', timeout: 15000 })
  await scanBtn.click()

  await expect(page.getByText('请先点顶部「🔑 设置密钥」')).toBeVisible({ timeout: 10000 })
  await expect(page.getByPlaceholder('管理密钥（ADMIN_API_KEY）')).toBeVisible()
})

test('填入密钥后扫描数据出现趋势榜（最火项目 Top10）', async ({ page }) => {
  await page.goto('/')
  await page.evaluate(() => localStorage.removeItem('trend_agent_admin_key'))
  await page.reload()

  // 点顶部「🔑 设置密钥」填入管理密钥
  await page.getByRole('button', { name: /设置密钥/ }).click()
  const keyInput = page.getByPlaceholder('管理密钥（ADMIN_API_KEY）')
  await keyInput.fill(ADMIN_KEY)
  await keyInput.blur() // 触发 change → 持久化到 localStorage

  const scanBtn = page.getByRole('button', { name: /扫描数据|重新扫描/ })
  await scanBtn.waitFor({ state: 'visible', timeout: 15000 })
  await scanBtn.click()

  // 离线闭环完成后，主内容（最火项目 Top10）出现
  await expect(page.getByText('最火项目 Top10')).toBeVisible({ timeout: 60000 })
})
