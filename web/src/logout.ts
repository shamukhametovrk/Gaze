import { api } from './api'

/** Bound the entire request, including reading an error response. */
export async function logoutWithDeadline(): Promise<void> {
  const controller = new AbortController()
  let timer: number | undefined
  const timeout = new Promise<never>((_, reject) => {
    timer = window.setTimeout(() => {
      reject(new Error('Sign out timed out'))
      controller.abort()
    }, 3000)
  })
  try {
    await Promise.race([api.logout(controller.signal), timeout])
  } finally {
    window.clearTimeout(timer)
  }
}
