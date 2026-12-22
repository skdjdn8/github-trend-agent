<script setup lang="ts">
import { ref, onErrorCaptured } from 'vue'

const error = ref<string | null>(null)

onErrorCaptured((err, _instance, info) => {
  error.value = err instanceof Error ? err.message : String(err)
  console.error('[ErrorBoundary]', err, info)
  return false // 阻止错误继续向上传播，避免整个应用白屏
})
</script>

<template>
  <div v-if="error" class="error-boundary">
    <div class="card" style="text-align: center; padding: 40px">
      <div style="font-size: 16px; font-weight: 600; margin-bottom: 8px">页面渲染出错了</div>
      <div class="error" style="margin-bottom: 16px">{{ error }}</div>
      <button @click="error = null">重试</button>
    </div>
  </div>
  <slot v-else />
</template>
