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
    stats: { repos: 3, top10: 3, picks: 1 },
    top10: [
      {
        rank: 1, full_name: 'a/one', description: '简介A', lang: 'Rust', lang_bucket: 'Rust', gate_result: 'pass',
        trend_score: 0.5, is_proxy: false, score_date: '2026-12-21', stars: 100, topics: [],
        momentum: { value: 10, pct: 0.1, source: 'snapshot' }, picks: [],
      },
      {
        rank: 2, full_name: 'b/two', description: '简介B', lang: 'PHP', lang_bucket: '其他', gate_result: 'fail',
        trend_score: 0.9, is_proxy: false, score_date: '2026-12-21', stars: 200, topics: [],
        momentum: { value: 50, pct: 0.2, source: 'snapshot' }, picks: [],
      },
      {
        rank: 3, full_name: 'c/three', description: null, lang: 'Go', lang_bucket: 'Go', gate_result: 'unknown',
        trend_score: 0.7, is_proxy: false, score_date: '2026-12-21', stars: 150, topics: [],
        momentum: { value: null, pct: null, source: 'proxy' }, picks: [],
      },
    ],
  }
}

describe('WeeklyTable', () => {
  it('按本周涨星数降序排列,无快照排最后', () => {
    const w = mount(WeeklyTable, { props: { weekly: weekly() } })
    const rows = w.findAll('tbody tr')
    expect(rows.length).toBe(3)
    // 顺序:b/two(+50) > a/one(+10) > c/three(无快照)
    const names = rows.map((r) => r.find('a.repo-link').text())
    expect(names).toEqual(['b/two', 'a/one', 'c/three'])
  })

  it('显示涨星数与需求信号', () => {
    const w = mount(WeeklyTable, { props: { weekly: weekly() } })
    expect(w.text()).toContain('本周涨幅榜')
    expect(w.text()).toContain('+50 星')
    expect(w.text()).toContain('+10 星')
    expect(w.text()).toContain('无快照')
    expect(w.text()).toContain('有需求')
    expect(w.text()).toContain('需求走低')
    expect(w.text()).toContain('待确认')
  })

  it('项目名是可点击的 GitHub 链接', () => {
    const w = mount(WeeklyTable, { props: { weekly: weekly() } })
    const link = w.find('a.repo-link')
    expect(link.attributes('href')).toBe('https://github.com/b/two')
  })
})
