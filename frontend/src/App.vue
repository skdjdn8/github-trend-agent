<script setup>
import { ref, computed, onMounted } from 'vue'
import StatTile from './components/StatTile.vue'
import TrendChart from './components/TrendChart.vue'
import ErrorBoundary from './components/ErrorBoundary.vue'

const repos = ref([])
const dailyDates = ref([])
const weeklyWeeks = ref([])
const marketSignals = ref({})
const daily = ref(null)
const weekly = ref(null)
const profile = ref(null)
const health = ref(null)
const loading = ref(true)
const scanning = ref(false)
const error = ref(null)

async function fetchJSON(url, opts) {
  const res = await fetch(url, opts)
  if (!res.ok) {
    let body = ''
    try { body = await res.text() } catch { /* ignore */ }
    throw new Error(`${res.status}: ${body || res.statusText}`)
  }
  return res.json()
}

async function load() {
  loading.value = true
  error.value = null
  try {
    const [ov, h] = await Promise.all([fetchJSON('/api/overview'), fetchJSON('/healthz')])
    repos.value = ov.repos || []
    dailyDates.value = ov.daily_dates || []
    weeklyWeeks.value = ov.weekly_weeks || []
    marketSignals.value = ov.market_signals || {}
    health.value = h

    const dailyDate = dailyDates.value[dailyDates.value.length - 1]
    const weeklyWeek = weeklyWeeks.value[weeklyWeeks.value.length - 1]
    const [d, w, p] = await Promise.all([
      dailyDate ? fetchJSON(`/api/daily/${dailyDate}`) : Promise.resolve(null),
      weeklyWeek ? fetchJSON(`/api/weekly/${weeklyWeek}`) : Promise.resolve(null),
      fetchJSON('/api/profile'),
    ])
    daily.value = d
    weekly.value = w
    profile.value = p
  } catch (e) {
    error.value = e && e.message ? e.message : String(e)
  } finally {
    loading.value = false
  }
}

async function scan() {
  scanning.value = true
  error.value = null
  try {
    await fetchJSON('/api/scan?mode=m3', { method: 'POST' })
    await load()
  } catch (e) {
    error.value = e && e.message ? e.message : String(e)
  } finally {
    scanning.value = false
  }
}

async function sendFeedback(fullName, signal) {
  error.value = null
  try {
    await fetchJSON('/api/feedback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ full_name: fullName, signal, source: 'web' }),
    })
    await load()
  } catch (e) {
    error.value = e && e.message ? e.message : String(e)
  }
}

const topRepos = computed(() =>
  [...repos.value]
    .filter((r) => r.trend_score != null)
    .sort((a, b) => b.trend_score - a.trend_score)
    .slice(0, 10),
)

const stats = computed(() => (daily.value && daily.value.stats) || {})
const gateBadge = (g) => ({ unknown: 'unknown', pass: 'pass', fail: 'fail' }[g] || 'unknown')
const fmt = (n) => (typeof n === 'number' ? n.toFixed(3) : '-')

onMounted(load)
</script>

<template>
  <ErrorBoundary>
  <header>
    <div>
      <h1>GitHub 趋势 Agent</h1>
      <div class="subtitle">发现新项目 → 热度评分 → 就业价值筛选 → LLM 深判 → 日报/周报 → 反馈飞轮</div>
    </div>
    <div class="actions">
      <span v-if="health" class="status-dot" :class="health.status === 'ok' ? 'ok' : 'off'"></span>
      <span v-if="health" style="font-size:12px;color:var(--text-secondary)">{{ health.counts?.repos ?? 0 }} 仓库 · {{ health.counts?.scores ?? 0 }} 评分</span>
      <button class="primary" :disabled="scanning" @click="scan">
        {{ scanning ? '扫描中…' : (dailyDates.length ? '重新扫描' : '扫描数据') }}
      </button>
    </div>
  </header>

  <div v-if="error" class="error">⚠ {{ error }}</div>

  <div v-if="loading">
    <div class="kpi-row">
      <div v-for="i in 4" :key="i" class="stat-tile skeleton" style="height: 70px"></div>
    </div>
    <div class="card skeleton" style="height: 340px"></div>
  </div>

  <template v-else-if="dailyDates.length === 0">
    <div class="card" style="text-align:center;padding:48px 18px">
      <div style="font-size:16px;font-weight:600;margin-bottom:8px">还没有数据</div>
      <div class="empty" style="margin-bottom:16px">点击「扫描数据」跑一次离线闭环（fixture + mock LLM，不联网），即可看到趋势榜与日报。</div>
      <button class="primary" :disabled="scanning" @click="scan">扫描数据</button>
    </div>
  </template>

  <template v-else>
    <div class="kpi-row">
      <StatTile label="仓库总数" :value="repos.length" hint="已评分" />
      <StatTile label="新面孔 (unknown)" :value="stats.unknown ?? '-'" hint="仅趋势信号，无就业数据" />
      <StatTile label="熟悉项 (pass)" :value="stats.pass ?? '-'" hint="有就业信号" />
      <StatTile label="探索 (fail)" :value="stats.fail ?? '-'" hint="非就业向，交飞轮" />
    </div>

    <div class="grid">
      <div class="card span-2">
        <h2>趋势榜 <span class="muted">top10 · trend_score（热度）</span></h2>
        <TrendChart :repos="repos" />
      </div>

      <div class="card">
        <h2>周报 Top10 <span class="muted" v-if="weekly">{{ weekly.week }}</span></h2>
        <table v-if="weekly && weekly.top10">
          <thead><tr><th class="num">#</th><th>项目</th><th>语言</th><th class="num">trend</th><th>gate</th></tr></thead>
          <tbody>
            <tr v-for="e in weekly.top10" :key="e.full_name">
              <td class="num">{{ e.rank }}</td>
              <td class="name">{{ e.full_name }}</td>
              <td class="meta">{{ e.lang }}</td>
              <td class="num">{{ fmt(e.trend_score) }}</td>
              <td><span class="badge" :class="gateBadge(e.gate_result)">{{ e.gate_result }}</span></td>
            </tr>
          </tbody>
        </table>
        <div v-else class="empty">暂无周报</div>
      </div>

      <div class="card">
        <h2>市场信号 <span class="muted">语言级 demand（rising/neutral/declining）</span></h2>
        <ul class="repo-list">
          <li v-for="(sig, stack) in marketSignals" :key="stack" class="repo-item">
            <span class="name">{{ stack }}</span>
            <span class="grow"></span>
            <span class="badge" :class="sig.level === 'declining' ? 'fail' : sig.level === 'rising' ? 'pass' : 'unknown'">{{ sig.level }}</span>
          </li>
        </ul>
      </div>
    </div>

    <div class="card">
      <h2>日报四栏 <span class="muted" v-if="daily">{{ daily.date }} · LLM={{ daily.llm_status }}</span></h2>
      <div class="columns">
        <div class="column">
          <h3>新面孔 · unknown（主角）</h3>
          <ul class="repo-list">
            <li v-for="r in daily.columns.new_faces" :key="r.full_name" class="repo-item">
              <span class="name">{{ r.full_name }}</span>
              <span class="grow"></span>
              <span class="badge lang">{{ r.lang }}</span>
              <span class="meta">{{ fmt(r.trend_score) }}</span>
            </li>
          </ul>
        </div>
        <div class="column">
          <h3>熟悉项 · pass（配角，按质量排序）</h3>
          <ul class="repo-list">
            <li v-for="r in daily.columns.familiar" :key="r.full_name" class="repo-item">
              <span class="name">{{ r.full_name }}</span>
              <span class="grow"></span>
              <span class="badge pass">{{ r.llm_verdict }}</span>
              <span class="meta">Q{{ r.quality_score != null ? r.quality_score.toFixed(0) : '-' }}</span>
              <span class="fb">
                <button class="on-up" title="up" @click="sendFeedback(r.full_name, 'up')">👍</button>
                <button class="on-star" title="star" @click="sendFeedback(r.full_name, 'star')">⭐</button>
                <button class="on-down" title="down" @click="sendFeedback(r.full_name, 'down')">👎</button>
              </span>
            </li>
          </ul>
        </div>
        <div class="column">
          <h3>探索 · fail（轮转抽取）</h3>
          <ul class="repo-list">
            <li v-for="r in daily.columns.explore" :key="r.full_name" class="repo-item">
              <span class="name">{{ r.full_name }}</span>
              <span class="grow"></span>
              <span class="badge lang">{{ r.lang }}</span>
              <span class="meta">cycle={{ r.cycle }}</span>
            </li>
          </ul>
        </div>
        <div class="column">
          <h3>关注池变化</h3>
          <div v-if="!daily.columns.watchlist_changes.added.length && !daily.columns.watchlist_changes.removed.length && !daily.columns.watchlist_changes.changed.length" class="empty">（无变化）</div>
          <ul class="repo-list">
            <li v-for="x in daily.columns.watchlist_changes.added" :key="'a'+x.full_name" class="repo-item"><span class="name">{{ x.full_name }}</span><span class="badge pass">added</span></li>
            <li v-for="x in daily.columns.watchlist_changes.removed" :key="'r'+x.full_name" class="repo-item"><span class="name">{{ x.full_name }}</span><span class="badge fail">removed</span></li>
            <li v-for="x in daily.columns.watchlist_changes.changed" :key="'c'+x.full_name" class="repo-item"><span class="name">{{ x.full_name }}</span><span class="badge unknown">changed</span></li>
          </ul>
        </div>
      </div>
    </div>

    <div class="grid">
      <div class="card">
        <h2>用户画像 <span class="muted">个性化（只影响排序，不改变 gate）</span></h2>
        <template v-if="profile && profile.present !== false">
          <div class="repo-item"><span class="meta">偏好语言</span><span class="grow"></span><span class="name">{{ (profile.preferred_langs || []).join(', ') || '-' }}</span></div>
          <div class="repo-item"><span class="meta">探索预算</span><span class="grow"></span><span class="name">{{ profile.explore_budget }}</span></div>
          <div class="repo-item"><span class="meta">样本数</span><span class="grow"></span><span class="name">{{ profile.label_count ?? 0 }}</span></div>
        </template>
        <div v-else class="empty">画像为空（无反馈样本）</div>
      </div>
      <div class="card">
        <h2>关于数据</h2>
        <p class="empty" style="line-height:1.6">演示数据来自<b>离线闭环</b>：仓库/反馈/LLM 均为 fixture + mock，明确标记，不联网、不代表真实结果。真实扫描需配置 <span class="mono">GH_TOKEN</span> 与 LLM key。</p>
      </div>
    </div>
  </template>
  </ErrorBoundary>
</template>
