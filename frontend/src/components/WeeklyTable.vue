<script setup lang="ts">
import type { WeeklyReport } from '../types'
import { fmt, gateBadge } from '../lib/format'

defineProps<{ weekly: WeeklyReport }>()
</script>

<template>
  <div class="card">
    <h2>周报 Top10 <span class="muted">{{ weekly.week }}</span></h2>
    <table>
      <thead>
        <tr><th class="num">#</th><th>项目</th><th>语言</th><th class="num">trend</th><th>gate</th></tr>
      </thead>
      <tbody>
        <tr v-for="e in weekly.top10" :key="e.full_name">
          <td class="num">{{ e.rank }}</td>
          <td class="name">{{ e.full_name }}</td>
          <td class="meta">{{ e.lang ?? '-' }}</td>
          <td class="num">{{ fmt(e.trend_score) }}</td>
          <td><span class="badge" :class="gateBadge(e.gate_result)">{{ e.gate_result ?? '-' }}</span></td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
