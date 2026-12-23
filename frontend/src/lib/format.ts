import type { GateResult, MarketSignal, Repo, SignalLevel, Verdict } from '../types'

/** gate 三态 → 徽标 CSS class；未知/缺省都归为 unknown。 */
export function gateBadge(gate: GateResult | null | undefined): 'unknown' | 'pass' | 'fail' {
  if (gate === 'pass') return 'pass'
  if (gate === 'fail') return 'fail'
  return 'unknown'
}

/** gate 三态 → 给人看的中文标签（产品语言，非内部字段名）。
 *  gate 只衡量「语言方向需求信号 + 采用证据」，不是就业价值本身。 */
export function gateLabel(gate: GateResult | null | undefined): string {
  if (gate === 'pass') return '有需求'
  if (gate === 'fail') return '需求走低'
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

/** 把 gate 结论 + 语言需求信号 → 一句「为什么这么判」的解释。 */
export function prospectReason(
  lang: string | null,
  gate: GateResult | null | undefined,
  signals: Record<string, MarketSignal>,
): string {
  const langName = lang ?? '该语言'
  const level = lang ? signals[lang]?.level : undefined

  if (gate === 'pass') {
    if (level === 'rising') return `「${langName}」需求上升`
    if (level === 'neutral') return `「${langName}」需求平稳`
    if (level === 'declining') return `「${langName}」需求下降，但有真实采用`
    return '有需求信号'
  }
  if (gate === 'fail') {
    if (level === 'declining') return `「${langName}」需求下降，且未被采用`
    return `「${langName}」需求走低`
  }
  return `「${langName}」暂无需求数据`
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
