// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { fetchJSON, errorDetail, errorKindLabel } from './http'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('errorDetail', () => {
  it('提取 FastAPI 的 detail 字段', () => {
    expect(errorDetail('{"detail":"管理密钥错误"}')).toBe('管理密钥错误')
  })

  it('detail 非字符串时序列化保留', () => {
    expect(errorDetail('{"detail":[{"msg":"bad"}]}')).toBe('[{"msg":"bad"}]')
  })

  it('非 JSON 原样返回', () => {
    expect(errorDetail('plain error')).toBe('plain error')
  })

  it('空串返回空串', () => {
    expect(errorDetail('')).toBe('')
  })
})

describe('fetchJSON', () => {
  it('成功时返回 JSON', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ ok: 1 }), { status: 200 })),
    )
    const data = await fetchJSON<{ ok: number }>('/api/x')
    expect(data).toEqual({ ok: 1 })
  })

  it('HTTP 错误:取出 detail 作为可读消息', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ detail: '管理密钥错误' }), { status: 401 })),
    )
    await expect(fetchJSON('/api/scan')).rejects.toMatchObject({
      kind: 'http',
      status: 401,
      message: '管理密钥错误',
    })
  })

  it('HTTP 错误且响应体非 JSON:保留原始文本', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('bad gateway', { status: 502 })))
    await expect(fetchJSON('/api/x')).rejects.toMatchObject({
      kind: 'http',
      status: 502,
      message: 'bad gateway',
    })
  })

  it('网络错误归类为 network', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch')
      }),
    )
    await expect(fetchJSON('/api/x')).rejects.toMatchObject({ kind: 'network' })
  })

  it('成功状态但非 JSON 归类为 json', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>', { status: 200 })))
    await expect(fetchJSON('/api/x')).rejects.toMatchObject({ kind: 'json' })
  })
})

describe('errorKindLabel', () => {
  it('映射错误种类到中文标签', () => {
    expect(errorKindLabel({ kind: 'network', message: '' })).toBe('网络错误')
    expect(errorKindLabel({ kind: 'http', status: 401, message: '' })).toBe('HTTP 401')
    expect(errorKindLabel({ kind: 'json', message: '' })).toBe('数据解析错误')
  })
})
