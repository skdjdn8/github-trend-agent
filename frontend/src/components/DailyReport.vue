<script setup lang="ts">
import type { DailyReport, FeedbackSignal } from '../types'
import { fmt } from '../lib/format'

defineProps<{ daily: DailyReport }>()
const emit = defineEmits<{ feedback: [fullName: string, signal: FeedbackSignal] }>()

function feedback(fullName: string, signal: FeedbackSignal): void {
  emit('feedback', fullName, signal)
}
</script>

<template>
  <div class="card">
    <h2>日报四栏 <span class="muted">{{ daily.date }} · LLM={{ daily.llm_status }}</span></h2>
    <div class="columns">
      <div class="column">
        <h3>新面孔 · unknown（主角）</h3>
        <ul class="repo-list">
          <li v-for="r in daily.columns.new_faces" :key="r.full_name" class="repo-item">
            <span class="name">{{ r.full_name }}</span>
            <span class="grow"></span>
            <span v-if="r.lang" class="badge lang">{{ r.lang }}</span>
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
            <span class="badge pass">{{ r.llm_verdict ?? '-' }}</span>
            <span class="meta">Q{{ r.quality_score != null ? r.quality_score.toFixed(0) : '-' }}</span>
            <span class="fb">
              <button class="on-up" title="up" @click="feedback(r.full_name, 'up')">👍</button>
              <button class="on-star" title="star" @click="feedback(r.full_name, 'star')">⭐</button>
              <button class="on-down" title="down" @click="feedback(r.full_name, 'down')">👎</button>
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
            <span v-if="r.lang" class="badge lang">{{ r.lang }}</span>
            <span class="meta">cycle={{ r.cycle }}</span>
          </li>
        </ul>
      </div>
      <div class="column">
        <h3>关注池变化</h3>
        <div
          v-if="!daily.columns.watchlist_changes.added.length && !daily.columns.watchlist_changes.removed.length && !daily.columns.watchlist_changes.changed.length"
          class="empty"
        >（无变化）</div>
        <ul class="repo-list">
          <li v-for="x in daily.columns.watchlist_changes.added" :key="'a' + x.full_name" class="repo-item">
            <span class="name">{{ x.full_name }}</span><span class="badge pass">added</span>
          </li>
          <li v-for="x in daily.columns.watchlist_changes.removed" :key="'r' + x.full_name" class="repo-item">
            <span class="name">{{ x.full_name }}</span><span class="badge fail">removed</span>
          </li>
          <li v-for="x in daily.columns.watchlist_changes.changed" :key="'c' + x.full_name" class="repo-item">
            <span class="name">{{ x.full_name }}</span><span class="badge unknown">changed</span>
          </li>
        </ul>
      </div>
    </div>
  </div>
</template>
