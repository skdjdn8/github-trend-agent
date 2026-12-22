import type { GateResult, Repo } from '../types'

/** gate 三态 → 徽标 CSS class；未知/缺省都归为 unknown。 */
export function gateBadge(gate: GateResult | null | undefined): 'unknown' | 'pass' | 'fail' {
  if (gate === 'pass') return 'pass'
  if (gate === 'fail') return 'fail'
  return 'unknown'
}

/** trend_score 数字 → 3 位小数文本；非数字返回 '-'。 */
export function fmt(n: number | null | undefined): string {
  return typeof n === 'number' ? n.toFixed(3) : '-'
}

/** 按 trend_score 降序取前 n 个（剔除没有 trend_score 的）。 */
export function topRepos(repos: Repo[], n: number): Repo[] {
  return repos
    .filter((r) => typeof r.trend_score === 'number')
    .sort((a, b) => (b.trend_score ?? 0) - (a.trend_score ?? 0))
    .slice(0, n)
}
