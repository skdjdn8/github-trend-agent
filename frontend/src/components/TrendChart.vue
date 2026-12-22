<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, watch } from 'vue'
import * as echarts from 'echarts/core'
import { BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { ECharts, EChartsCoreOption } from 'echarts/core'
import type { Repo } from '../types'
import { githubUrl } from '../lib/format'

echarts.use([BarChart, GridComponent, TooltipComponent, CanvasRenderer])

const props = defineProps<{ repos: Repo[] }>()

const el = ref<HTMLElement | null>(null)
let chart: ECharts | null = null
let darkQuery: MediaQueryList | null = null
let onResize: (() => void) | null = null

// 单色系(sequential 的锚点蓝):浅/深两套,由系统主题切换。文字/轴/网格用墨色 token。
const LIGHT = { text: '#666666', grid: '#e7e7e7', axis: '#c2c2c2', bar: '#257de0', name: '#191919' }
const DARK = { text: '#9c9c9c', grid: '#303030', axis: '#474747', bar: '#338ced', name: '#efefef' }

function isDark(): boolean {
  return !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches)
}

function render(): void {
  if (!chart) return
  const c = isDark() ? DARK : LIGHT
  // 排名水平条形:趋势分降序、最大在上
  const top = [...props.repos]
    .filter((r) => r.trend_score != null)
    .sort((a, b) => (b.trend_score ?? 0) - (a.trend_score ?? 0))
    .slice(0, 10)
    .reverse()

  const option: EChartsCoreOption = {
    grid: { left: 8, right: 60, top: 8, bottom: 8, containLabel: true },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      backgroundColor: isDark() ? '#191919' : '#ffffff',
      borderColor: isDark() ? '#303030' : '#e7e7e7',
      textStyle: { color: isDark() ? '#efefef' : '#191919' },
      formatter: (params: unknown) => {
        const arr = params as Array<{ dataIndex: number }>
        const r = top[arr[0].dataIndex]
        if (!r) return ''
        const lang = r.lang ? `<br/>语言: ${r.lang}` : ''
        return `<b>${r.full_name}</b><br/>trend_score: ${(r.trend_score ?? 0).toFixed(4)}` +
          `<br/>gate: ${r.gate_result ?? '-'}<br/>stars: ${r.stars ?? '-'}${lang}`
      },
    },
    xAxis: {
      type: 'value',
      min: 0,
      max: 1,
      axisLabel: { color: c.text, fontSize: 11 },
      splitLine: { lineStyle: { color: c.grid, width: 1 } },
      axisLine: { lineStyle: { color: c.axis } },
    },
    yAxis: {
      type: 'category',
      data: top.map((r) => r.full_name),
      axisLabel: { color: c.name, fontSize: 12, width: 130, overflow: 'truncate', triggerEvent: true },
      axisLine: { lineStyle: { color: c.axis } },
      axisTick: { show: false },
    },
    series: [
      {
        type: 'bar',
        data: top.map((r) => r.trend_score),
        cursor: 'pointer', // 悬停显示手型,提示可点
        barWidth: 16, // 细条,<=24px
        itemStyle: { color: c.bar, borderRadius: [0, 4, 4, 0] }, // 数据端圆角,基线端直角
        label: {
          show: true,
          position: 'right',
          color: c.text,
          fontSize: 11,
          formatter: (p: unknown) => Number((p as { value: number }).value).toFixed(3),
        },
      },
    ],
  }
  chart.setOption(option)
}

onMounted(() => {
  if (!el.value) return
  chart = echarts.init(el.value)
  // 点击柱子或 y 轴名称 → 打开对应 GitHub 仓库
  // 柱子点击时 name 是 full_name;y 轴标签点击时 value 是 full_name(且 name 是轴名)。
  // 直接取「含 '/' 的那个」最稳。
  function openRepo(name: string): void {
    // 用临时 <a> 触发,比 window.open 更不易被弹窗拦截器挡下
    const a = document.createElement('a')
    a.href = githubUrl(name)
    a.target = '_blank'
    a.rel = 'noopener noreferrer'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
  }
  chart.on('click', (params: unknown) => {
    const p = params as { name?: unknown; value?: unknown }
    for (const c of [p.name, p.value]) {
      if (typeof c === 'string' && c.includes('/')) {
        openRepo(c)
        return
      }
    }
  })
  render()
  darkQuery = window.matchMedia('(prefers-color-scheme: dark)')
  darkQuery.addEventListener('change', render)
  onResize = () => chart && chart.resize()
  window.addEventListener('resize', onResize)
})

onBeforeUnmount(() => {
  if (darkQuery) darkQuery.removeEventListener('change', render)
  if (onResize) window.removeEventListener('resize', onResize)
  if (chart) {
    chart.dispose()
    chart = null
  }
})

watch(() => props.repos, render, { deep: true })
</script>

<template>
  <div ref="el" style="width: 100%; height: 340px"></div>
</template>
