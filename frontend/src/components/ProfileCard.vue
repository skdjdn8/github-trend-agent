<script setup lang="ts">
import type { Profile } from '../types'

defineProps<{ profile: Profile | null }>()
</script>

<template>
  <div class="card">
    <h2>你的偏好 <span class="muted">根据你的 👍👎 自动学习，越用越贴合</span></h2>
    <template v-if="profile && profile.present !== false">
      <div class="repo-item">
        <span class="meta">偏好的语言</span>
        <span class="grow"></span>
        <span class="name">{{ (profile.preferred_langs ?? []).join(', ') || '-' }}</span>
      </div>
      <div class="repo-item">
        <span class="meta">已收集反馈</span>
        <span class="grow"></span>
        <span class="name">{{ profile.label_count ?? 0 }} 条</span>
      </div>
    </template>
    <div v-else class="empty">还没有反馈——去上面的项目点几个 👍👎，它就会记住你的偏好</div>
  </div>
</template>
