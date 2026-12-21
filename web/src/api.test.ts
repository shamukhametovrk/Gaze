import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, errorText } from './api'

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); localStorage.setItem('gaze-language', 'ru') })

describe('API client', () => {
  it.each(['api_incompatible', 'https_required', 'session_invalid', 'session_not_found', 'internal_error'])(
    'keeps technical details of %s out of messages', code => {
      for (const language of ['ru', 'en']) {
        localStorage.setItem('gaze-language', language)
        const message = errorText({ code, status: 400, message: 'raw error' })
        expect(message).not.toMatch(/raw error|api|https|session|сесси/i)
      }
    },
  )

  it.each(['http://gaze.test', 'http://localhost.example', 'http://127.0.0.2'])('blocks login to %s', async url => {
    vi.stubGlobal('location', new URL(url))
    const fetch = vi.spyOn(globalThis, 'fetch')
    await expect(api.login('test')).rejects.toMatchObject({ code: 'https_required' })
    expect(fetch).not.toHaveBeenCalled()
  })

  it.each(['https://gaze.test', 'http://localhost:8000', 'http://127.0.0.1:8000'])('allows %s without redirects', async url => {
    vi.stubGlobal('location', new URL(url))
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 201 }))
    await api.login('test')
    expect(fetch).toHaveBeenCalledWith('/api/auth/sessions', expect.objectContaining({
      mode: 'same-origin', redirect: 'error',
    }))
  })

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
