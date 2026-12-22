// @vitest-environment jsdom
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import WeeklyTable from './WeeklyTable.vue'
import type { WeeklyReport } from '../types'

function weekly(): WeeklyReport {
  return {
    week: '2026-W52',
    start: '2026-12-21',
    end: '2026-12-27',
    llm_status: 'mock',
    stats: { repos: 3, top10: 2, picks: 1 },
    top10: [
      {
        rank: 1, full_name: 'a/one', lang: 'Rust', lang_bucket: 'Rust', gate_result: 'pass',
        trend_score: 0.9, is_proxy: false, score_date: '2026-12-21', stars: 100, topics: [],
        momentum: { value: 10, pct: 0.1, source: 'snapshot' }, picks: [],
      },
      {
        rank: 2, full_name: 'b/two', lang: 'PHP', lang_bucket: '其他', gate_result: 'fail',
        trend_score: 0.5, is_proxy: false, score_date: '2026-12-21', stars: 200, topics: [],
        momentum: { value: null, pct: null, source: 'proxy' }, picks: [],
      },
    ],
  }
}

describe('WeeklyTable', () => {
  it('渲染 top10 行与 gate 徽标', () => {
    const w = mount(WeeklyTable, { props: { weekly: weekly() } })
    expect(w.findAll('tbody tr').length).toBe(2)
    expect(w.text()).toContain('a/one')
    expect(w.text()).toContain('b/two')
    expect(w.text()).toContain('pass')
    expect(w.text()).toContain('fail')
  })
})
