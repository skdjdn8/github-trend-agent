<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import StatTile from './components/StatTile.vue'
import TrendChart from './components/TrendChart.vue'
import DailyReport from './components/DailyReport.vue'
import WeeklyTable from './components/WeeklyTable.vue'
import MarketSignals from './components/MarketSignals.vue'
import ProfileCard from './components/ProfileCard.vue'
import ErrorBoundary from './components/ErrorBoundary.vue'
import { useDashboard } from './composables/useDashboard'
import { errorText, errorKindLabel } from './lib/http'

const {
  repos,
  totalRepos,
  dailyDates,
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
} = useDashboard()

const showIntro = ref(true)
const showKeyInput = ref(false)

// 鉴权失败(401/503)时自动展开密钥输入框,让用户能立刻补填/修正
watch(error, (e) => {
  if (e && (e.status === 401 || e.status === 503)) showKeyInput.value = true
})

onMounted(() => {
  load()
  resumeScan()
})
</script>

<template>
  <ErrorBoundary>
    <header>
      <div>
        <h1>GitHub 趋势 Agent</h1>
        <div class="subtitle">每天从 GitHub 新项目里，帮你挑出「正在涨星、语言方向又有需求」的那几个</div>
      </div>
      <div class="actions">
        <span class="status-dot" :class="error ? 'off' : 'ok'"></span>
        <span style="font-size: 12px; color: var(--text-secondary)">
          {{ totalRepos }} 仓库 · {{ dailyDates.length }} 天数据
        </span>
        <span v-if="scanMode" class="badge" :class="scanMode === 'real' ? 'pass' : 'unknown'" :title="scanNote">
          {{ scanMode === 'real' ? '真实数据' : '演示数据' }}
        </span>
        <button :title="adminKey ? '已保存管理密钥(点击修改)' : '设置管理密钥(用于扫描/反馈)'" @click="showKeyInput = !showKeyInput">
          {{ adminKey ? '🔑 已保存' : '🔑 设置密钥' }}
        </button>
        <template v-if="showKeyInput">
          <input
            v-model="adminKey"
            type="password"
            placeholder="管理密钥（ADMIN_API_KEY）"
            style="width: 180px"
            @change="setAdminKey(adminKey)"
          />
          <button v-if="adminKey" title="清除已保存的管理密钥" @click="clearAdminKey">清除</button>
        </template>
        <button class="primary" :disabled="scanning" @click="scan">
          {{ scanning ? (scanProgress || '扫描中…') : dailyDates.length ? '重新扫描' : '扫描数据' }}
        </button>
      </div>
    </header>

    <div class="card intro">
      <div style="display: flex; justify-content: space-between; align-items: center">
        <h2 style="margin: 0">这是什么？</h2>
        <button @click="showIntro = !showIntro">{{ showIntro ? '收起' : '展开' }}</button>
      </div>
      <div v-if="showIntro" class="intro-body">
        <p>这个页面每天帮你从 GitHub 上「最近新出现、正在涨星」的项目里，挑出<b>既热门、语言方向又有需求</b>的几个。</p>
        <p>三个栏位：<b>🔥 新热点</b>（按热度分排名前列）、<b>✅ 值得关注</b>（热度列前，AI 深判质量）、<b>⏳ 观察中</b>（探索池轮转）。语言需求只是每项的旁注标签，不决定分栏。</p>
        <p>你在项目上点 👍👎，它就会记住你的偏好，越用越贴合你。</p>
      </div>
    </div>

    <div v-if="error" class="error">
      <span>⚠ [{{ errorKindLabel(error) }}] {{ errorText(error) }}</span>
      <button class="retry" @click="load">重试</button>
    </div>

    <div v-if="loading">
      <div class="kpi-row">
        <div v-for="i in 4" :key="i" class="stat-tile skeleton" style="height: 70px"></div>
      </div>
      <div class="card skeleton" style="height: 340px"></div>
    </div>

    <template v-else-if="dailyDates.length === 0">
      <div class="card" style="text-align: center; padding: 48px 18px">
        <div style="font-size: 16px; font-weight: 600; margin-bottom: 8px">还没有数据</div>
        <div class="empty" style="margin-bottom: 16px">
          先在顶部点「🔑 设置密钥」填入你的 ADMIN_API_KEY，再点击「扫描数据」跑一次。
        </div>
        <button class="primary" :disabled="scanning" @click="scan">扫描数据</button>
      </div>
    </template>

    <template v-else>
      <div class="kpi-row">
        <StatTile label="追踪的项目" :value="totalRepos" hint="已评分" />
        <StatTile label="🔥 新热点" :value="daily?.stats.selected.new_faces ?? '-'" hint="按热度分排名前列" />
        <StatTile label="✅ 值得关注" :value="daily?.stats.selected.familiar ?? '-'" hint="热度列前 · AI 深判" />
        <StatTile label="⏳ 观察中" :value="daily?.stats.selected.explore ?? '-'" hint="探索池轮转" />
      </div>

      <div class="grid">
        <div class="card span-2">
          <h2>最火项目 Top10 <span class="muted">按热度分排序</span></h2>
          <TrendChart :repos="repos" />
        </div>

        <WeeklyTable v-if="weekly" :weekly="weekly" />
        <MarketSignals :signals="marketSignals" />
      </div>

      <DailyReport v-if="daily" :daily="daily" :signals="marketSignals" @feedback="sendFeedback" />

      <div class="grid">
        <ProfileCard :profile="profile" />
        <div class="card">
          <h2>关于数据</h2>
          <p class="empty" style="line-height: 1.6">
            顶部的「扫描」/ 反馈按钮需要先在 🔑 填入管理密钥（.env 里的 ADMIN_API_KEY）。
            扫描会自动判断：<b>配置了 GH_TOKEN → 真实 GitHub 扫描</b>；未配置 → <b>离线演示数据</b>（fixture + mock，明确标记、不代表真实结果）。
            真实扫描还需配置 LLM key 才有 AI 深判，否则「值得关注」栏回退为按热度排序。
          </p>
        </div>
      </div>
    </template>
  </ErrorBoundary>
</template>
