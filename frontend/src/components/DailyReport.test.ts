// @vitest-environment jsdom
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import DailyReport from './DailyReport.vue'
import type { DailyReport as DailyReportType } from '../types'

function daily(): DailyReportType {
  return {
    date: '2026-12-22',
    llm_status: 'mock',
    quotas: { new_faces: 5, familiar: 3, explore: 1 },
    stats: { unknown: 1, pass: 1, fail: 0, selected: { new_faces: 1, familiar: 1, explore: 0 } },
    columns: {
      new_faces: [
        {
          full_name: 'a/new', description: '新项目简介', lang: 'Zig', stars: 100, forks: 2, trend_score: 0.4,
          gate_result: 'unknown', is_proxy: true, reason: 'x', verdict: 'unknown',
        },
      ],
      familiar: [
        {
          full_name: 'b/fam', description: '熟悉项目简介', lang: 'Go', stars: 200, forks: 3, trend_score: 0.5,
          gate_result: 'pass', is_proxy: false, llm_verdict: 'strong_yes',
          quality_score: 80, reason: 'x',
        },
      ],
      explore: [],
      watchlist_changes: { added: [{ full_name: 'c/wl' }], removed: [], changed: [] },
    },
  }
}

describe('DailyReport', () => {
  it('渲染四栏内容', () => {
    const w = mount(DailyReport, { props: { daily: daily(), signals: {} } })
    expect(w.text()).toContain('a/new')
    expect(w.text()).toContain('b/fam')
    expect(w.text()).toContain('c/wl')
  })

  it('点反馈按钮 emit feedback 事件', async () => {
    const w = mount(DailyReport, { props: { daily: daily(), signals: {} } })
    await w.find('button.on-up').trigger('click')
    const emitted = w.emitted('feedback')
    expect(emitted).toBeTruthy()
    expect(emitted![0]).toEqual(['b/fam', 'up'])
  })
})
