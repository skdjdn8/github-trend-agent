<script setup lang="ts">
import { computed } from 'vue'
import type { Repo } from '../types'
import { fmt, gateLabel, githubUrl } from '../lib/format'

const props = defineProps<{
  repos: Repo[]
  descriptions: Record<string, string>
}>()

// top10 按热度分降序(最火在上)
const topRepos = computed(() =>
  [...props.repos]
    .filter((r) => r.trend_score != null)
    .sort((a, b) => (b.trend_score ?? 0) - (a.trend_score ?? 0))
    .slice(0, 10),
)

function tooltip(r: Repo): string {
  return [
    r.full_name,
    `语言: ${r.lang ?? '-'}`,
    `热度分: ${fmt(r.trend_score)}`,
    r.stars != null ? `stars: ${r.stars}` : '',
    `就业前景: ${gateLabel(r.gate_result)}`,
  ]
    .filter(Boolean)
    .join('\n')
}
</script>

<template>
  <div class="hbar-chart">
    <div v-for="r in topRepos" :key="r.full_name" class="hbar-row">
      <div class="hbar-name-col">
        <a
          class="hbar-name repo-link"
          :href="githubUrl(r.full_name)"
          target="_blank"
          rel="noopener"
          :title="tooltip(r)"
        >{{ r.full_name }}</a>
        <div v-if="descriptions[r.full_name]" class="hbar-desc">{{ descriptions[r.full_name] }}</div>
      </div>
      <div class="hbar-track">
        <div class="hbar-fill" :style="{ width: `${((r.trend_score ?? 0) * 100).toFixed(1)}%` }"></div>
      </div>
      <span class="hbar-value">{{ fmt(r.trend_score) }}</span>
    </div>
    <div v-if="!topRepos.length" class="empty">暂无数据</div>
  </div>
</template>
