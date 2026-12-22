// @vitest-environment jsdom
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import StatTile from './StatTile.vue'

describe('StatTile', () => {
  it('渲染 label 和 value', () => {
    const w = mount(StatTile, { props: { label: '仓库总数', value: 15 } })
    expect(w.text()).toContain('仓库总数')
    expect(w.text()).toContain('15')
  })

  it('hint 可选，缺省不渲染', () => {
    const without = mount(StatTile, { props: { label: 'x', value: 1 } })
    expect(without.find('.hint').exists()).toBe(false)

    const withHint = mount(StatTile, { props: { label: 'x', value: 1, hint: '提示' } })
    expect(withHint.text()).toContain('提示')
  })
})
