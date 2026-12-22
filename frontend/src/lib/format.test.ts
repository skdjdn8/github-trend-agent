import { describe, it, expect } from 'vitest'
import { gateBadge, gateLabel, signalLabel, fmt, topRepos } from './format'
import type { Repo } from '../types'

function repo(full_name: string, trend_score: number | null, overrides: Partial<Repo> = {}): Repo {
  return {
    full_name,
    lang: null,
    lang_bucket: null,
    stars: null,
    forks: null,
    trend_score,
    gate_result: null,
    ...overrides,
  }
}

describe('gateBadge', () => {
  it('映射三种 gate 到对应 CSS class', () => {
    expect(gateBadge('pass')).toBe('pass')
    expect(gateBadge('fail')).toBe('fail')
    expect(gateBadge('unknown')).toBe('unknown')
  })

  it('null / undefined 归为 unknown', () => {
    expect(gateBadge(null)).toBe('unknown')
    expect(gateBadge(undefined)).toBe('unknown')
  })
})

describe('gateLabel', () => {
  it('翻译三种 gate 为中文', () => {
    expect(gateLabel('pass')).toBe('有前景')
    expect(gateLabel('fail')).toBe('衰落')
    expect(gateLabel('unknown')).toBe('待确认')
    expect(gateLabel(null)).toBe('待确认')
    expect(gateLabel(undefined)).toBe('待确认')
  })
})

describe('signalLabel', () => {
  it('翻译需求信号为中文', () => {
    expect(signalLabel('rising')).toBe('需求↑')
    expect(signalLabel('neutral')).toBe('需求平稳')
    expect(signalLabel('declining')).toBe('需求↓')
  })
})

describe('fmt', () => {
  it('数字保留 3 位小数', () => {
    expect(fmt(0.5085714285714284)).toBe('0.509')
    expect(fmt(0)).toBe('0.000')
    expect(fmt(1)).toBe('1.000')
  })

  it('非数字返回占位符', () => {
    expect(fmt(null)).toBe('-')
    expect(fmt(undefined)).toBe('-')
  })
})

describe('topRepos', () => {
  it('按 trend_score 降序取前 n 个', () => {
    const repos = [repo('a/low', 0.3), repo('b/high', 0.9), repo('c/mid', 0.5)]
    expect(topRepos(repos, 2).map((r) => r.full_name)).toEqual(['b/high', 'c/mid'])
  })

  it('剔除没有 trend_score 的仓库', () => {
    const repos = [repo('a/null', null), repo('b/ok', 0.7)]
    expect(topRepos(repos, 10).map((r) => r.full_name)).toEqual(['b/ok'])
  })

  it('n 超过长度时返回全部(降序)', () => {
    const repos = [repo('a', 0.1), repo('b', 0.8), repo('c', 0.5)]
    expect(topRepos(repos, 10).map((r) => r.full_name)).toEqual(['b', 'c', 'a'])
  })

  it('空数组返回空数组', () => {
    expect(topRepos([], 5)).toEqual([])
  })

  it('并列时保持稳定(不改变输入顺序)', () => {
    const repos = [repo('a', 0.5), repo('b', 0.5), repo('c', 0.5)]
    expect(topRepos(repos, 3).map((r) => r.full_name)).toEqual(['a', 'b', 'c'])
  })
})
