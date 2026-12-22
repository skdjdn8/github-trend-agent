import type { DashboardError } from '../types'

/**
 * 带错误分类的 fetch + JSON 解析。
 * 把「网络错误 / HTTP 错误 / JSON 解析错误」三类区分开，
 * 由调用方决定如何展示与重试，而不是混成一个字符串甩进同一条横幅。
 */
export async function fetchJSON<T>(url: string, opts?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(url, opts)
  } catch (e) {
    throw {
      kind: 'network',
      message: e instanceof Error ? e.message : String(e),
      context: url,
    } satisfies DashboardError
  }

  if (!res.ok) {
    let body = ''
    try {
      body = await res.text()
    } catch {
      /* 读不到 body 就只用状态码 */
    }
    throw {
      kind: 'http',
      status: res.status,
      message: body || res.statusText,
      context: url,
    } satisfies DashboardError
  }

  try {
    return (await res.json()) as T
  } catch {
    throw {
      kind: 'json',
      message: `响应不是合法 JSON: ${url}`,
      context: url,
    } satisfies DashboardError
  }
}

export function errorText(e: unknown): string {
  if (e && typeof e === 'object' && 'message' in e && typeof (e as { message: unknown }).message === 'string') {
    return (e as { message: string }).message
  }
  return String(e)
}

/** 错误种类 → 人类可读标签，展示在错误横幅上。 */
export function errorKindLabel(e: DashboardError): string {
  switch (e.kind) {
    case 'network':
      return '网络错误'
    case 'http':
      return `HTTP ${e.status ?? '错误'}`
    case 'json':
      return '数据解析错误'
    default:
      return '未知错误'
  }
}
