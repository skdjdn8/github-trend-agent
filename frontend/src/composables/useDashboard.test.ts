// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { useDashboard } from './useDashboard'

beforeEach(() => {
  localStorage.clear()
})

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('useDashboard 管理密钥', () => {
  it('没填密钥时 scan 不发请求,并给出可读提示', async () => {
    const fetchSpy = vi.fn()
    vi.stubGlobal('fetch', fetchSpy)
    const d = useDashboard()
    expect(d.adminKey.value).toBe('')

    await d.scan()

    expect(fetchSpy).not.toHaveBeenCalled()
    expect(d.error.value?.status).toBe(401)
    expect(d.error.value?.message).toContain('设置密钥')
  })

  it('没填密钥时 sendFeedback 同样被拦截', async () => {
    const fetchSpy = vi.fn()
    vi.stubGlobal('fetch', fetchSpy)
    const d = useDashboard()

    await d.sendFeedback('a/b', 'up')

    expect(fetchSpy).not.toHaveBeenCalled()
    expect(d.error.value?.status).toBe(401)
  })

  it('setAdminKey 持久化(去除首尾空白),clearAdminKey 清除', () => {
    const d = useDashboard()
    d.setAdminKey('  secret  ')
    expect(d.adminKey.value).toBe('secret')
    expect(localStorage.getItem('trend_agent_admin_key')).toBe('secret')

    d.clearAdminKey()
    expect(d.adminKey.value).toBe('')
    expect(localStorage.getItem('trend_agent_admin_key')).toBeNull()
  })

  it('填了密钥后 scan 会带 X-Admin-Key 头并轮询到结果', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = []
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init })
      // 扫描现在是后台任务:POST 拿 job_id,GET 轮询到 done
      if (url.includes('/api/scan') && init?.method === 'POST') {
        return new Response(JSON.stringify({ job_id: 'j1', status: 'running' }), { status: 202 })
      }
      if (url.includes('/api/scan/j1')) {
        return new Response(
          JSON.stringify({
            job_id: 'j1', status: 'done', phase: '完成', progress: 100,
            result: { rc: 0, mode: 'offline', note: 'n', db_path: 'x', daily_dates: [], weekly_weeks: [] },
          }),
          { status: 200 },
        )
      }
      if (url.includes('/api/overview')) {
        return new Response(
          JSON.stringify({
            repos: [],
            total_repos: 0,
            daily_dates: [],
            weekly_weeks: [],
            market_signals: {},
          }),
          { status: 200 },
        )
      }
      if (url.includes('/api/profile')) {
        return new Response(JSON.stringify({ present: false }), { status: 200 })
      }
      return new Response('{}', { status: 200 })
    })
    vi.stubGlobal('fetch', fetchSpy)

    const d = useDashboard()
    d.setAdminKey('my-key')
    await d.scan()

    const scanCall = calls.find((c) => c.url.includes('/api/scan') && c.init?.method === 'POST')
    expect(scanCall).toBeTruthy()
    expect((scanCall!.init?.headers as Record<string, string>)['X-Admin-Key']).toBe('my-key')
    expect(d.scanMode.value).toBe('offline')
    // 轮询也发起了
    expect(calls.some((c) => c.url.includes('/api/scan/j1'))).toBe(true)
  })
})
