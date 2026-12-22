<script setup lang="ts">
import type { MarketSignal } from '../types'

defineProps<{ signals: Record<string, MarketSignal> }>()

function levelBadge(level: MarketSignal['level']): string {
  return level === 'declining' ? 'fail' : level === 'rising' ? 'pass' : 'unknown'
}
</script>

<template>
  <div class="card">
    <h2>市场信号 <span class="muted">语言级 demand（rising/neutral/declining）</span></h2>
    <ul class="repo-list">
      <li v-for="(sig, stack) in signals" :key="stack" class="repo-item">
        <span class="name">{{ stack }}</span>
        <span class="grow"></span>
        <span class="badge" :class="levelBadge(sig.level)">{{ sig.level }}</span>
      </li>
    </ul>
  </div>
</template>
