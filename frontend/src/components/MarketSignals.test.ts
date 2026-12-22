// @vitest-environment jsdom
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import MarketSignals from './MarketSignals.vue'
import type { MarketSignal } from '../types'

describe('MarketSignals', () => {
  it('渲染语言信号与中文需求标签', () => {
    const signals: Record<string, MarketSignal> = {
      Rust: { level: 'rising', source: 'seed', updated_at: '2026-12-21' },
      PHP: { level: 'declining', source: 'seed', updated_at: '2026-12-21' },
    }
    const w = mount(MarketSignals, { props: { signals } })
    expect(w.text()).toContain('Rust')
    expect(w.text()).toContain('需求↑')
    expect(w.text()).toContain('PHP')
    expect(w.text()).toContain('需求↓')
  })

  it('level 映射到正确的徽标 class', () => {
    const signals: Record<string, MarketSignal> = {
      Rust: { level: 'rising', source: 's', updated_at: 'd' },
      Go: { level: 'neutral', source: 's', updated_at: 'd' },
      PHP: { level: 'declining', source: 's', updated_at: 'd' },
    }
    const w = mount(MarketSignals, { props: { signals } })
    const badges = w.findAll('.badge')
    expect(badges[0].classes()).toContain('pass') // rising
    expect(badges[1].classes()).toContain('unknown') // neutral
    expect(badges[2].classes()).toContain('fail') // declining
  })
})
