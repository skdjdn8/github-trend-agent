<script setup lang="ts">
import { computed } from 'vue'
import type { WeeklyReport } from '../types'
import { gateBadge, gateLabel, githubUrl } from '../lib/format'

const props = defineProps<{
  weekly: WeeklyReport
  descriptions: Record<string, string>
}>()

// 按「本周涨星数」降序;无快照(proxy)排最后
const byMomentum = computed(() =>
  [...props.weekly.top10].sort((a, b) => {
    const av = a.momentum.value
    const bv = b.momentum.value
    if (av == null && bv == null) return 0
    if (av == null) return 1
    if (bv == null) return -1
    return bv - av
  }),
)

function momentumText(value: number | null): string {
  if (value == null) return '无快照'
  return `${value >= 0 ? '+' : ''}${value} 星`
}
</script>

<template>
  <div class="card">
    <h2>本周涨幅榜 <span class="muted">{{ weekly.week }} · 按本周涨星数排序</span></h2>
    <table>
      <thead>
        <tr><th class="num">#</th><th>项目</th><th>语言</th><th class="num">本周涨星</th><th>就业前景</th></tr>
      </thead>
      <tbody>
        <tr v-for="(e, i) in byMomentum" :key="e.full_name">
          <td class="num">{{ i + 1 }}</td>
          <td>
            <a class="repo-link" :href="githubUrl(e.full_name)" target="_blank" rel="noopener">{{ e.full_name }}</a>
            <div v-if="descriptions[e.full_name]" class="cell-desc">{{ descriptions[e.full_name] }}</div>
          </td>
          <td class="meta">{{ e.lang ?? '-' }}</td>
          <td class="num">{{ momentumText(e.momentum.value) }}</td>
          <td><span class="badge" :class="gateBadge(e.gate_result)">{{ gateLabel(e.gate_result) }}</span></td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
