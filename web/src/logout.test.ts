import { afterEach, describe, expect, it, vi } from 'vitest'
import { logoutWithDeadline } from './logout'

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

describe('sign out deadline', () => {
  it('finishes immediately on a fast response', async () => {
    vi.useFakeTimers()
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 204 }))
    await expect(logoutWithDeadline()).resolves.toBeUndefined()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('aborts and rejects after three seconds even if fetch never settles', async () => {
    vi.useFakeTimers()
    let signal: AbortSignal | undefined
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => {
      signal = init?.signal ?? undefined
      return new Promise(() => {})
    })
    const result = logoutWithDeadline()
    const rejection = expect(result).rejects.toThrow('Sign out timed out')
    await vi.advanceTimersByTimeAsync(2999)
    expect(signal?.aborted).toBe(false)
    await vi.advanceTimersByTimeAsync(1)
    await rejection
    expect(signal?.aborted).toBe(true)
    expect(fetch).toHaveBeenCalledTimes(1)
  })
})
