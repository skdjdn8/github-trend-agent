import type { GateResult, MarketSignal, Repo, SignalLevel, Verdict } from '../types'

/** gate 三态 → 徽标 CSS class；未知/缺省都归为 unknown。 */
export function gateBadge(gate: GateResult | null | undefined): 'unknown' | 'pass' | 'fail' {
  if (gate === 'pass') return 'pass'
  if (gate === 'fail') return 'fail'
  return 'unknown'
}

/** gate 三态 → 给人看的中文标签（产品语言，非内部字段名）。 */
export function gateLabel(gate: GateResult | null | undefined): string {
  if (gate === 'pass') return '有前景'
  if (gate === 'fail') return '衰落'
  return '待确认'
}

/** 语言级需求信号 → 给人看的中文标签。 */
export function signalLabel(level: SignalLevel): string {
  return { rising: '需求↑', neutral: '需求平稳', declining: '需求↓' }[level]
}

/** GitHub 仓库 full_name → 仓库主页 URL。 */
export function githubUrl(fullName: string): string {
  return `https://github.com/${fullName}`
}

/** LLM 深判结论 → 给人看的中文标签。 */
export function verdictLabel(v: Verdict | null | undefined): string {
  if (v === 'strong_yes') return '强烈推荐'
  if (v === 'weak_yes') return '推荐'
  if (v === 'no') return '一般'
  return '-'
}

/** 把 gate 结论 + 语言需求信号 → 一句「为什么是这个前景」的解释。 */
export function prospectReason(
  lang: string | null,
  gate: GateResult | null | undefined,
  signals: Record<string, MarketSignal>,
): string {
  const langName = lang ?? '该语言'
  const level = lang ? signals[lang]?.level : undefined

  if (gate === 'pass') {
    if (level === 'rising') return `「${langName}」需求上升，就业前景好`
    if (level === 'neutral') return `「${langName}」需求平稳，有就业前景`
    if (level === 'declining') return `「${langName}」需求下降，但有真实采用`
    return '有就业前景'
  }
  if (gate === 'fail') {
    if (level === 'declining') return `「${langName}」需求下降，且未被采用`
    return `「${langName}」就业前景弱`
  }
  return `「${langName}」暂无就业需求数据`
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
