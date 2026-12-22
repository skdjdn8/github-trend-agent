<script setup lang="ts">
import type { Profile } from '../types'

defineProps<{ profile: Profile | null }>()
</script>

<template>
  <div class="card">
    <h2>用户画像 <span class="muted">个性化（只影响排序，不改变 gate）</span></h2>
    <template v-if="profile && profile.present !== false">
      <div class="repo-item">
        <span class="meta">偏好语言</span>
        <span class="grow"></span>
        <span class="name">{{ (profile.preferred_langs ?? []).join(', ') || '-' }}</span>
      </div>
      <div class="repo-item">
        <span class="meta">探索预算</span>
        <span class="grow"></span>
        <span class="name">{{ profile.explore_budget ?? '-' }}</span>
      </div>
      <div class="repo-item">
        <span class="meta">样本数</span>
        <span class="grow"></span>
        <span class="name">{{ profile.label_count ?? 0 }}</span>
      </div>
    </template>
    <div v-else class="empty">画像为空（无反馈样本）</div>
  </div>
</template>
