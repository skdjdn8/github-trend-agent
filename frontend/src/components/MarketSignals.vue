<script setup lang="ts">
import type { MarketSignal } from '../types'
import { signalLabel } from '../lib/format'

defineProps<{ signals: Record<string, MarketSignal> }>()

function levelBadge(level: MarketSignal['level']): string {
  return level === 'declining' ? 'fail' : level === 'rising' ? 'pass' : 'unknown'
}
</script>

<template>
  <div class="card">
    <h2>技术栈需求 <span class="muted">这个语言方向的需求趋势（人工维护的信号表）</span></h2>
    <ul class="repo-list">
      <li v-for="(sig, stack) in signals" :key="stack" class="repo-item">
        <span class="name">{{ stack }}</span>
        <span class="grow"></span>
        <span class="badge" :class="levelBadge(sig.level)">{{ signalLabel(sig.level) }}</span>
      </li>
    </ul>
  </div>
</template>
