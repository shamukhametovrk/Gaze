import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, errorText } from './api'

afterEach(() => { vi.restoreAllMocks(); localStorage.setItem('gaze-language', 'ru') })

describe('API client', () => {
  it('creates a web session without exposing token handling to JavaScript', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 201 }))
    await api.login('long-password')
    expect(fetch).toHaveBeenCalledWith('/api/auth/sessions', expect.objectContaining({
      method: 'POST', credentials: 'same-origin',
      body: JSON.stringify({ password: 'long-password', client_type: 'web' }),
    }))
  })

  it('preserves stable API error codes for localized handling', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ code: 'invalid_password', message: 'invalid' }), { status: 401 }))
    await expect(api.login('wrong')).rejects.toMatchObject({ code: 'invalid_password', status: 401 })
    expect(errorText(Object.assign(new Error('x'), { code: 'invalid_password' }))).toContain('Неверный пароль')
  })

  it('returns English API messages when English is selected', () => {
    localStorage.setItem('gaze-language', 'en')
    expect(errorText(Object.assign(new Error('x'), { code: 'invalid_password' }))).toBe('Incorrect password. Check it and try again.')
  })
})
