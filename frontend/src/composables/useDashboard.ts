import { ref } from 'vue'
import { fetchJSON } from '../lib/http'
import type {
  DailyReport,
  DashboardError,
  FeedbackSignal,
  MarketSignal,
  Overview,
  Profile,
  ScanJob,
  WeeklyReport,
} from '../types'

/**
 * 仪表盘取数/状态。把所有 fetch 流程集中到一处，
 * 组件只消费返回的状态，不再各自手写 try/catch/finally。
 */
const ADMIN_KEY_STORAGE = 'trend_agent_admin_key'
const ACTIVE_JOB_STORAGE = 'trend_agent_active_job'
const SCAN_POLL_TIMEOUT_MS = 10 * 60 * 1000   // 轮询上限 10 分钟,避免网络 stall 时 UI 永久卡住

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
  const scanProgress = ref('')
  const adminKey = ref(localStorage.getItem(ADMIN_KEY_STORAGE) || '')

  function setAdminKey(key: string): void {
    adminKey.value = key.trim()
    localStorage.setItem(ADMIN_KEY_STORAGE, adminKey.value)
  }

  function clearAdminKey(): void {
    adminKey.value = ''
    localStorage.removeItem(ADMIN_KEY_STORAGE)
  }

  function adminHeaders(): Record<string, string> {
    return adminKey.value ? { 'X-Admin-Key': adminKey.value } : {}
  }

  /**
   * 写操作（扫描/反馈）前先确认本地已填密钥：没填就直接给出可读提示，
   * 不再发一个注定被后端 401/503 拒绝的请求。
   */
  function requireLocalKey(context: string): boolean {
    if (adminKey.value) return true
    error.value = {
      kind: 'http',
      status: 401,
      message: '请先点顶部「🔑 设置密钥」，填入管理密钥（.env 里的 ADMIN_API_KEY）再操作',
      context,
    } satisfies DashboardError
    return false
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

  async function pollJob(jobId: string): Promise<ScanJob | null> {
    // 轮询到 done/error;超时或失败返回 null(不抛,由调用方决定提示)
    const deadline = Date.now() + SCAN_POLL_TIMEOUT_MS
    for (;;) {
      await new Promise((r) => setTimeout(r, 800))
      const job = await fetchJSON<ScanJob>(`/api/scan/${jobId}`, { headers: adminHeaders() })
      scanProgress.value = job.phase || '运行中'
      if (job.status === 'done' || job.status === 'error') return job
      if (Date.now() > deadline) {
        error.value = {
          kind: 'http',
          status: 408,
          message: '扫描超时(仍在后台运行,稍后刷新页面查看)',
          context: '/api/scan',
        } satisfies DashboardError
        return null
      }
    }
  }

  async function scan(): Promise<void> {
    if (!requireLocalKey('/api/scan')) return
    scanning.value = true
    error.value = null
    scanProgress.value = '排队中'
    try {
      const { job_id } = await fetchJSON<{ job_id: string }>('/api/scan?mode=auto', {
        method: 'POST',
        headers: adminHeaders(),
      })
      localStorage.setItem(ACTIVE_JOB_STORAGE, job_id)
      const job = await pollJob(job_id)
      localStorage.removeItem(ACTIVE_JOB_STORAGE)
      if (job == null) return
      if (job.status === 'done') {
        scanMode.value = job.result?.mode ?? 'auto'
        scanNote.value = job.result?.note ?? ''
      } else {
        error.value = {
          kind: 'http',
          status: 500,
          message: job.error || '扫描失败',
          context: '/api/scan',
        } satisfies DashboardError
      }
      await load()
    } catch (e) {
      error.value = e as DashboardError
    } finally {
      scanning.value = false
      scanProgress.value = ''
    }
  }

  /** 页面刷新后,若上一次扫描还在后台跑,恢复轮询(不再丢失 job_id)。 */
  async function resumeScan(): Promise<void> {
    const jobId = localStorage.getItem(ACTIVE_JOB_STORAGE)
    if (!jobId || !adminKey.value) return
    localStorage.removeItem(ACTIVE_JOB_STORAGE)
    scanning.value = true
    scanProgress.value = '恢复中'
    try {
      const job = await pollJob(jobId)
      if (job == null) return
      if (job.status === 'done') {
        scanMode.value = job.result?.mode ?? 'auto'
        scanNote.value = job.result?.note ?? ''
      } else {
        error.value = {
          kind: 'http',
          status: 500,
          message: job.error || '扫描失败',
          context: '/api/scan',
        } satisfies DashboardError
      }
      await load()
    } catch (e) {
      error.value = e as DashboardError
    } finally {
      scanning.value = false
      scanProgress.value = ''
    }
  }

  async function sendFeedback(fullName: string, signal: FeedbackSignal): Promise<void> {
    if (!requireLocalKey('/api/feedback')) return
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
    scanProgress,
    adminKey,
    setAdminKey,
    clearAdminKey,
    load,
    scan,
    resumeScan,
    sendFeedback,
  }
}
