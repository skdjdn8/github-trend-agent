<script setup lang="ts">
import { onMounted } from 'vue'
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
  load,
  scan,
  sendFeedback,
} = useDashboard()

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
        <span class="status-dot" :class="error ? 'off' : 'ok'"></span>
        <span style="font-size: 12px; color: var(--text-secondary)">
          {{ totalRepos }} 仓库 · {{ dailyDates.length }} 天数据
        </span>
        <button class="primary" :disabled="scanning" @click="scan">
          {{ scanning ? '扫描中…' : dailyDates.length ? '重新扫描' : '扫描数据' }}
        </button>
      </div>
    </header>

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
          点击「扫描数据」跑一次离线闭环（fixture + mock LLM，不联网），即可看到趋势榜与日报。
        </div>
        <button class="primary" :disabled="scanning" @click="scan">扫描数据</button>
      </div>
    </template>

    <template v-else>
      <div class="kpi-row">
        <StatTile label="仓库总数" :value="totalRepos" hint="已评分" />
        <StatTile label="新面孔 (unknown)" :value="daily?.stats.unknown ?? '-'" hint="仅趋势信号，无就业数据" />
        <StatTile label="熟悉项 (pass)" :value="daily?.stats.pass ?? '-'" hint="有就业信号" />
        <StatTile label="探索 (fail)" :value="daily?.stats.fail ?? '-'" hint="非就业向，交飞轮" />
      </div>

      <div class="grid">
        <div class="card span-2">
          <h2>趋势榜 <span class="muted">top10 · trend_score（热度）</span></h2>
          <TrendChart :repos="repos" />
        </div>

        <WeeklyTable v-if="weekly" :weekly="weekly" />
        <MarketSignals :signals="marketSignals" />
      </div>

      <DailyReport v-if="daily" :daily="daily" @feedback="sendFeedback" />

      <div class="grid">
        <ProfileCard :profile="profile" />
        <div class="card">
          <h2>关于数据</h2>
          <p class="empty" style="line-height: 1.6">
            演示数据来自<b>离线闭环</b>：仓库/反馈/LLM 均为 fixture + mock，明确标记，不联网、不代表真实结果。
            真实扫描需配置 <span class="mono">GH_TOKEN</span> 与 LLM key。
          </p>
        </div>
      </div>
    </template>
  </ErrorBoundary>
</template>
