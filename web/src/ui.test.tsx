import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './ui'

afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.setItem('gaze-language', 'ru') })
beforeEach(() => cleanup())
const ok = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

describe('Gaze web flow', () => {
  it('names devices without exposing identifiers and explains sign-out in both languages', async () => {
    const date = '2026-01-01T10:00:00Z'
    const device = { session_id: 'private-session', collector_id: 'private-device', client_type: 'android',
      collector_name: 'Pixel', created_at: date, last_used_at: date, expires_at: date }
    vi.spyOn(globalThis, 'fetch').mockImplementation(async url =>
      ok({ items: String(url).endsWith('/auth/sessions') ? [device] : [], next_cursor: null }))
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Устройства' }))
    await screen.findByRole('button', { name: 'Выйти на устройстве «Pixel»' })
    expect(document.body.textContent).not.toMatch(/сборщик|клиент|сесси|private-/i)
    fireEvent.click(screen.getByRole('button', { name: 'Выйти на всех устройствах' }))
    expect(screen.getByRole('dialog')).toHaveTextContent('На сайте вы останетесь в аккаунте')
    fireEvent.click(screen.getByRole('button', { name: 'Отмена' }))
    fireEvent.click(screen.getByRole('button', { name: 'EN' }))
    await screen.findByRole('button', { name: 'Sign out on “Pixel”' })
    fireEvent.click(screen.getByRole('button', { name: 'Sign out on all devices' }))
    expect(await screen.findByRole('dialog', { name: 'Sign out on all devices?' })).toHaveTextContent('Unsent activity will be deleted')
    expect(document.body.textContent).not.toMatch(/collector|client|session|private-/i)
  })

  it.each([false, true])('validates before changing the password (revoke=%s)', async revoke => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(ok({ items: [], next_cursor: null }))
    render(<App />)
    await screen.findByRole('heading', { name: 'Мой день' })
    fireEvent.click(screen.getByRole('button', { name: 'Безопасность' }))
    fireEvent.change(screen.getByLabelText('Текущий пароль'), { target: { value: 'old password here' } })
    fireEvent.change(screen.getByLabelText('Новый пароль'), { target: { value: 'new password here' } })
    fireEvent.change(screen.getByLabelText('Повторите новый пароль'), { target: { value: 'new password here' } })
    fireEvent.click(screen.getByRole('button', { name: 'Продолжить' }))
    await screen.findByRole('dialog', { name: 'Выйти везде после смены пароля?' })
    expect(fetch.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: revoke ? 'Да' : 'Нет' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/auth/password', expect.objectContaining({
      method: 'PUT', body: JSON.stringify({ current_password: 'old password here', new_password: 'new password here', revoke_all_sessions: revoke }),
    })))
    if (revoke) await screen.findByRole('heading', { name: 'С возвращением' })
    else await screen.findByText('Пароль изменён.')
  })

  it('warns about the last backup failure and clears the warning after success', async () => {
    let failed = true
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/backup/status')) {
        return ok({ last_success: null, last_attempt: { result: failed ? 'failed' : 'success', error: failed ? 'disk full' : null } })
      }
      return ok({ items: [], next_cursor: null })
    })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('резервную копию')
    failed = false
    fireEvent.focus(window)
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
  })

  it('keeps the session visible after an unconfirmed sign out and retries only on command', async () => {
    let attempts = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
      if (init?.method === 'DELETE') {
        attempts++
        if (attempts === 1) throw new Error('offline')
        return new Response(null, { status: 204 })
      }
      return ok({ items: [], next_cursor: null })
    })
    render(<App />)
    await screen.findByRole('heading', { name: 'Мой день' })
    fireEvent.click(screen.getByRole('button', { name: 'Выйти' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Выход не подтверждён')
    expect(screen.getByRole('heading', { name: 'Мой день' })).toBeInTheDocument()
    expect(attempts).toBe(1)
    fireEvent.click(screen.getByRole('button', { name: 'Выйти' }))
    await screen.findByRole('heading', { name: 'С возвращением' })
    expect(attempts).toBe(2)
  })

  it('allows retry after an incorrect password and then shows history filters', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(ok({ code: 'session_invalid', message: 'expired' }, 401))
      .mockResolvedValueOnce(ok({ code: 'invalid_password', message: 'wrong' }, 401))
      .mockResolvedValueOnce(ok({ session_id: 'web-session' }, 201))
      .mockResolvedValueOnce(ok({ items: [] }))
      .mockImplementation(async () => ok({ items: [], next_cursor: null }))
    render(<App />)
    const password = await screen.findByLabelText('Пароль')
    fireEvent.change(password, { target: { value: 'incorrect' } })
    fireEvent.click(screen.getByRole('button', { name: /войти в gaze/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Неверный пароль')
    fireEvent.change(password, { target: { value: 'correct-password' } })
    fireEvent.click(screen.getByRole('button', { name: /войти в gaze/i }))
    await screen.findByRole('heading', { name: 'Мой день' })
    fireEvent.click(screen.getByRole('button', { name: 'История' }))
    expect(await screen.findByRole('heading', { name: 'История активности' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /показать историю/i }))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/api/activity-intervals?'), expect.anything()))
    expect(await screen.findByText('Нет данных')).toBeInTheDocument()
  })

  it('enforces password length before requesting a validation challenge', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(ok({ items: [] }))
    render(<App />)
    await screen.findByRole('heading', { name: 'Мой день' })
    fireEvent.click(screen.getByRole('button', { name: 'История' }))
    await screen.findByRole('heading', { name: 'История активности' })
    fireEvent.click(screen.getByRole('button', { name: 'Безопасность' }))
    fireEvent.change(screen.getByLabelText('Текущий пароль'), { target: { value: 'current' } })
    fireEvent.change(screen.getByLabelText('Новый пароль'), { target: { value: 'short' } })
    fireEvent.change(screen.getByLabelText('Повторите новый пароль'), { target: { value: 'short' } })
    fireEvent.click(screen.getByRole('button', { name: 'Продолжить' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('от 15 до 128')
  })

  it('switches the login screen to English and remembers the selection', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(ok({ code: 'session_invalid', message: 'expired' }, 401))
    render(<App />)
    await screen.findByRole('heading', { name: 'С возвращением' })
    fireEvent.click(screen.getByRole('button', { name: 'EN' }))
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Welcome back' })).toBeInTheDocument())
    expect(localStorage.getItem('gaze-language')).toBe('en')
    expect(document.documentElement.lang).toBe('en')
    expect(screen.getByLabelText('Password')).toBeInTheDocument()
  })

  it('switches authenticated history between English and Russian', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(ok({ items: [], next_cursor: null }))
    render(<App />)
    await screen.findByRole('heading', { name: 'Мой день' })
    fireEvent.click(screen.getByRole('button', { name: 'История' }))
    await screen.findByRole('heading', { name: 'История активности' })
    fireEvent.click(screen.getByRole('button', { name: 'EN' }))
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Activity history' })).toBeInTheDocument())
    expect(screen.getByLabelText('From')).toBeInTheDocument()
    expect(screen.getByLabelText('Device')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'RU' }))
    await waitFor(() => expect(screen.getByRole('heading', { name: 'История активности' })).toBeInTheDocument())
    expect(screen.getByLabelText('Начало периода')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Выйти' })).toBeInTheDocument()
  })
})
