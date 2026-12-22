import { ref } from 'vue'
import { fetchJSON } from '../lib/http'
import type {
  DailyReport,
  DashboardError,
  FeedbackSignal,
  MarketSignal,
  Overview,
  Profile,
  WeeklyReport,
} from '../types'

/**
 * 仪表盘取数/状态。把所有 fetch 流程集中到一处，
 * 组件只消费返回的状态，不再各自手写 try/catch/finally。
 */
const ADMIN_KEY_STORAGE = 'trend_agent_admin_key'

export function useDashboard() {
  const repos = ref<Overview['repos']>([])
  const totalRepos = ref(0)
  const dailyDates = ref<string[]>([])
  const weeklyWeeks = ref<string[]>([])
  const marketSignals = ref<Record<string, MarketSignal>>({})
  const daily = ref<DailyReport | null>(null)
  const weekly = ref<WeeklyReport | null>(null)
  const profile = ref<Profile | null>(null)
  const loading = ref(true)
  const scanning = ref(false)
  const error = ref<DashboardError | null>(null)
  const scanMode = ref('')
  const scanNote = ref('')
  const adminKey = ref(localStorage.getItem(ADMIN_KEY_STORAGE) || '')

  function setAdminKey(key: string): void {
    adminKey.value = key.trim()
    localStorage.setItem(ADMIN_KEY_STORAGE, adminKey.value)
  }

  function adminHeaders(): Record<string, string> {
    return adminKey.value ? { 'X-Admin-Key': adminKey.value } : {}
  }

  async function load(): Promise<void> {
    loading.value = true
    error.value = null
    try {
      const [ov, p] = await Promise.all([
        fetchJSON<Overview>('/api/overview'),
        fetchJSON<Profile>('/api/profile'),
      ])
      repos.value = ov.repos
      totalRepos.value = ov.total_repos
      dailyDates.value = ov.daily_dates
      weeklyWeeks.value = ov.weekly_weeks
      marketSignals.value = ov.market_signals
      profile.value = p

      const dailyDate = dailyDates.value[dailyDates.value.length - 1]
      const weeklyWeek = weeklyWeeks.value[weeklyWeeks.value.length - 1]
      const [d, w] = await Promise.all([
        dailyDate ? fetchJSON<DailyReport>(`/api/daily/${dailyDate}`) : Promise.resolve(null),
        weeklyWeek ? fetchJSON<WeeklyReport>(`/api/weekly/${weeklyWeek}`) : Promise.resolve(null),
      ])
      daily.value = d
      weekly.value = w
    } catch (e) {
      error.value = e as DashboardError
    } finally {
      loading.value = false
    }
  }

  async function scan(): Promise<void> {
    scanning.value = true
    error.value = null
    try {
      await fetchJSON<{ mode?: string; note?: string }>('/api/scan?mode=auto', {
        method: 'POST',
        headers: adminHeaders(),
      }).then((r) => {
        // 记录本次扫描是真实还是离线演示,用于前端提示
        scanMode.value = r.mode ?? 'auto'
        scanNote.value = r.note ?? ''
      })
      await load()
    } catch (e) {
      error.value = e as DashboardError
    } finally {
      scanning.value = false
    }
  }

  async function sendFeedback(fullName: string, signal: FeedbackSignal): Promise<void> {
    error.value = null
    try {
      await fetchJSON<unknown>('/api/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...adminHeaders() },
        body: JSON.stringify({ full_name: fullName, signal, source: 'web' }),
      })
      await load()
    } catch (e) {
      error.value = e as DashboardError
    }
  }

  return {
    repos,
    totalRepos,
    dailyDates,
    weeklyWeeks,
    marketSignals,
    daily,
    weekly,
    profile,
    loading,
    scanning,
    error,
    scanMode,
    scanNote,
    adminKey,
    setAdminKey,
    load,
    scan,
    sendFeedback,
  }
}
