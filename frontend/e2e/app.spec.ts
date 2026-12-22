import { test, expect } from '@playwright/test'

test('页面加载并渲染标题与头部', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveTitle(/GitHub 趋势 Agent/)
  await expect(page.getByRole('heading', { name: 'GitHub 趋势 Agent' })).toBeVisible()
})

test('扫描数据后出现趋势榜', async ({ page }) => {
  await page.goto('/')

  // 首次进入是空态，点「扫描数据」跑离线闭环
  const scanBtn = page.getByRole('button', { name: /扫描数据|重新扫描/ })
  await scanBtn.waitFor({ state: 'visible', timeout: 15000 })
  await scanBtn.click()

  // 离线闭环完成后，主内容（趋势榜）出现
  await expect(page.getByText('趋势榜')).toBeVisible({ timeout: 60000 })
})
