import i18n from './i18n'

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message)
  }
}

export async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch(`/api/${path}`, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await response.json().catch(() => null)
  if (response.ok) return data as T
  const error = data?.error
  const key = `errors.${error?.code}`
  // Translate by code; an error this build does not know falls back to the server's English.
  const message = error && i18n.exists(key) ? i18n.t(key, error.params) : (error?.message ?? i18n.t('errors.unknown'))
  throw new ApiError(response.status, error?.code ?? 'unknown', message)
}

export type Me = { email: string; name: string; role: 'admin' | 'member'; mcp_url: string }
export type Source = { id: string; name: string; status: 'awaiting_credentials' | 'connected' }
export type Token = { id: string; name: string; expires_at: string; last_used_at: string | null }
export type Job = {
  id: string
  action: 'deploy' | 'stop'
  status: 'pending' | 'running' | 'succeeded' | 'failed'
  log: string
  created_at: string
}
export type User = { id: string; email: string; role: 'admin' | 'member' }
export type AuditEntry = { id: number; at: string; email: string | null; via: string; action: string }
