
export type Source = 'android' | 'browser_extension' | 'windows_agent'
export type Activity = {
  interval_id: string; collector_id: string; source: Source; target_type: 'application' | 'website'
  target_id: string; started_at: string; ended_at: string; end_reason: string
}
export type Page = { items: Activity[]; next_cursor: string | null }
export type Collector = { collector_id: string; client_type: Source; name: string }
export type BackupStatus = { last_success: string | null; last_attempt: { result: string; error: string | null } | null }
export type CollectorSession = {
  session_id: string; collector_name?: string; client_type: Source; collector_id: string; created_at: string; last_used_at: string; expires_at: string
}
export type ApiError = Error & { status?: number; code?: string }

async function request(path: string, init?: RequestInit): Promise<Response> {
  if (typeof location !== 'undefined' && location.protocol !== 'https:' &&
      !(location.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(location.hostname))) {
    throw Object.assign(new Error('Требуется HTTPS'), { code: 'https_required' }) as ApiError
  }
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      ...init, credentials: 'same-origin', mode: 'same-origin', redirect: 'error',
      headers: { ...(init?.body ? { 'Content-Type': 'application/json' } : {}), ...init?.headers },
    })
  }
  catch { throw Object.assign(new Error('Ошибка подключения'), { code: 'network_error' }) as ApiError }
  if (!response.ok) {
    let payload: { code?: string; message?: string } = {}
    try { payload = await response.json() } catch { /* empty response */ }
    if (((response.status === 404 || response.status === 405) && (!payload.code || payload.code === 'internal_error')) || payload.code === 'api_version_unsupported') {
      throw Object.assign(new Error('Обновите страницу'), { status: response.status, code: 'api_incompatible' }) as ApiError
    }
    const error = Object.assign(new Error(payload.message || 'Ошибка подключения'), { status: response.status, code: payload.code }) as ApiError
    throw error
  }
  return response
}

export const api = {
  backupStatus: async (): Promise<BackupStatus> => (await request('/backup/status')).json(),
  login: (password: string) => request('/auth/sessions', { method: 'POST', body: JSON.stringify({ password, client_type: 'web' }) }),
  logout: (signal: AbortSignal) => request('/auth/sessions/current', { method: 'DELETE', signal }),
  history: async (params: URLSearchParams, signal?: AbortSignal): Promise<Page> => (await request(`/activity-intervals?${params}`, { signal })).json(),
  sessions: async (signal?: AbortSignal): Promise<CollectorSession[]> => (await (await request('/auth/sessions', { signal })).json()).items,
  collectors: async (from?: string, to?: string): Promise<Collector[]> => {
    const query = from && to ? '?' + new URLSearchParams({ from, to }) : ''
    return (await (await request('/auth/collectors' + query)).json()).items
  },
  renameCollector: (id: string, name: string) => request('/auth/collectors/' + encodeURIComponent(id), { method: 'PUT', body: JSON.stringify({ name }) }),
  revoke: (id: string) => request(`/auth/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  revokeAll: () => request('/auth/sessions', { method: 'DELETE' }),
  validatePassword: (current_password: string, new_password: string) => request('/auth/password/validate', { method: 'POST', body: JSON.stringify({ current_password, new_password }) }),
  changePassword: (current_password: string, new_password: string, revoke_all_sessions: boolean) => request('/auth/password', { method: 'PUT', body: JSON.stringify({ current_password, new_password, revoke_all_sessions }) }),
}

export function isUnauthorized(error: unknown) { return (error as ApiError)?.code === 'session_invalid' }
export function getUILanguage(): 'ru' | 'en' {
  return getLanguage()
}
export function errorText(error: unknown, fallback = 'Ошибка подключения') {
  const e = error as ApiError
  const en = getUILanguage() === 'en'
  if (e?.code === 'https_required') return en ? 'Use HTTPS to connect to Gaze.' : 'Для подключения к Gaze используйте HTTPS.'
  if (e?.code === 'api_incompatible') return en ? 'The API has changed. Refresh this page.' : 'Версия API несовместима. Обновите страницу.'
  if (e?.code === 'invalid_password') return en ? 'Incorrect password. Check it and try again.' : 'Неверный пароль. Проверьте ввод и попробуйте ещё раз.'
  if (e?.code === 'invalid_current_password') return en ? 'The current password is incorrect.' : 'Текущий пароль указан неверно.'
  if (e?.code === 'password_policy_violation') return en ? 'The new password must be 15–128 characters long.' : 'Новый пароль должен содержать от 15 до 128 символов.'
  if (e?.code === 'too_many_requests') return en ? 'Too many attempts. Try again later.' : 'Слишком много попыток. Попробуйте позже.'
  if (e?.code === 'session_not_found') return en ? 'This session has already ended. Refresh the list.' : 'Сессия уже завершена. Обновите список.'
  if (e?.code === 'network_error' || !e?.status) return en ? translateText(fallback, 'en') : fallback
  if (e?.code === 'session_invalid') return en ? 'Your session has expired. Sign in again.' : 'Сессия завершена. Войдите снова.'
  if (e?.code === 'validation_error' || e?.code === 'invalid_cursor') return en ? 'Some information is invalid. Review your input and try again.' : 'Некоторые данные некорректны. Проверьте ввод и попробуйте ещё раз.'
  if (e?.code === 'internal_error') return en ? 'The service could not complete the request. Try again.' : 'Не удалось выполнить запрос. Попробуйте ещё раз.'
  if (e.status) return en ? 'The request could not be completed. Try again.' : 'Не удалось выполнить запрос. Попробуйте ещё раз.'
  return fallback
}
import { getLanguage, translateText } from './i18n'
