<script setup lang="ts">
import type { DailyReport, FeedbackSignal, MarketSignal } from '../types'
import { fmt, githubUrl, prospectReason, verdictLabel } from '../lib/format'

defineProps<{
  daily: DailyReport
  signals: Record<string, MarketSignal>
}>()
const emit = defineEmits<{ feedback: [fullName: string, signal: FeedbackSignal] }>()

function feedback(fullName: string, signal: FeedbackSignal): void {
  emit('feedback', fullName, signal)
}
</script>

<template>
  <div class="card">
    <h2>今日推荐 <span class="muted">{{ daily.date }}</span></h2>
    <div v-if="daily.insight" class="insight">
      <span class="insight-label">🤖 今日解读</span> {{ daily.insight }}
    </div>
    <div class="columns">
      <div class="column">
        <h3>🔥 新热点 <span class="muted">按热度分排名前列</span></h3>
        <div class="project-list">
          <div v-for="r in daily.columns.new_faces" :key="r.full_name" class="project">
            <div class="project-head">
              <a class="name repo-link" :href="githubUrl(r.full_name)" target="_blank" rel="noopener">{{ r.full_name }}</a>
              <span v-if="r.lang" class="badge lang">{{ r.lang }}</span>
            </div>
            <div v-if="r.description" class="project-desc">{{ r.description }}</div>
            <div class="project-reason">{{ prospectReason(r.lang, r.gate_result, signals) }}</div>
          </div>
          <div v-if="!daily.columns.new_faces.length" class="empty">暂无</div>
        </div>
      </div>

      <div class="column">
        <h3>✅ 值得关注 <span class="muted">热度列前 · AI 深判</span></h3>
        <div class="project-list">
          <div v-for="r in daily.columns.familiar" :key="r.full_name" class="project">
            <div class="project-head">
              <a class="name repo-link" :href="githubUrl(r.full_name)" target="_blank" rel="noopener">{{ r.full_name }}</a>
              <span v-if="r.lang" class="badge lang">{{ r.lang }}</span>
              <span class="badge pass">{{ verdictLabel(r.llm_verdict) }}</span>
            </div>
            <div v-if="r.description" class="project-desc">{{ r.description }}</div>
            <div class="project-reason">{{ prospectReason(r.lang, r.gate_result, signals) }}</div>
            <div class="project-foot">
              <span class="meta">热度 {{ fmt(r.trend_score) }} · AI 评分 {{ r.quality_score != null ? r.quality_score.toFixed(0) : '-' }}</span>
              <span class="grow"></span>
              <span class="fb">
                <button class="on-up" title="感兴趣" @click="feedback(r.full_name, 'up')">👍</button>
                <button class="on-star" title="收藏" @click="feedback(r.full_name, 'star')">⭐</button>
                <button class="on-down" title="不感兴趣" @click="feedback(r.full_name, 'down')">👎</button>
              </span>
            </div>
          </div>
          <div v-if="!daily.columns.familiar.length" class="empty">暂无</div>
        </div>
      </div>

      <div class="column">
        <h3>⏳ 观察中 <span class="muted">探索池轮转</span></h3>
        <div class="project-list">
          <div v-for="r in daily.columns.explore" :key="r.full_name" class="project">
            <div class="project-head">
              <a class="name repo-link" :href="githubUrl(r.full_name)" target="_blank" rel="noopener">{{ r.full_name }}</a>
              <span v-if="r.lang" class="badge lang">{{ r.lang }}</span>
            </div>
            <div v-if="r.description" class="project-desc">{{ r.description }}</div>
            <div class="project-reason">{{ prospectReason(r.lang, r.gate_result, signals) }}</div>
          </div>
          <div v-if="!daily.columns.explore.length" class="empty">暂无</div>
        </div>
      </div>

      <div class="column">
        <h3>🔔 关注列表变化</h3>
        <div class="project-list">
          <div v-if="!daily.columns.watchlist_changes.added.length && !daily.columns.watchlist_changes.removed.length && !daily.columns.watchlist_changes.changed.length" class="empty">（无变化）</div>
          <div v-for="x in daily.columns.watchlist_changes.added" :key="'a' + x.full_name" class="project">
            <div class="project-head">
              <a class="name repo-link" :href="githubUrl(x.full_name)" target="_blank" rel="noopener">{{ x.full_name }}</a>
              <span class="badge pass">新增关注</span>
            </div>
          </div>
          <div v-for="x in daily.columns.watchlist_changes.removed" :key="'r' + x.full_name" class="project">
            <div class="project-head">
              <a class="name repo-link" :href="githubUrl(x.full_name)" target="_blank" rel="noopener">{{ x.full_name }}</a>
              <span class="badge fail">移出</span>
            </div>
          </div>
          <div v-for="x in daily.columns.watchlist_changes.changed" :key="'c' + x.full_name" class="project">
            <div class="project-head">
              <a class="name repo-link" :href="githubUrl(x.full_name)" target="_blank" rel="noopener">{{ x.full_name }}</a>
              <span class="badge unknown">数据变化</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
