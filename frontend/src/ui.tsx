import { useCallback, useEffect, useState, type InputHTMLAttributes, type ReactNode, type SubmitEvent } from 'react'
import { api } from './api'

export function useApi<T>(path: string, pollMs?: number) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState('')
  const reload = useCallback(
    () =>
      api<T>(path).then(
        (d) => (setData(d), setError('')),
        (e: Error) => setError(e.message),
      ),
    [path],
  )
  useEffect(() => {
    void reload()
    if (!pollMs) return
    const timer = setInterval(reload, pollMs)
    return () => clearInterval(timer)
  }, [reload, pollMs])
  return { data, error, reload }
}

export function Field({ label, ...input }: { label: string } & InputHTMLAttributes<HTMLInputElement>) {
  return (
    <label>
      {label}
      <input {...input} />
    </label>
  )
}

/** Submits its named inputs, disables itself while busy and shows any error. */
export function Form(props: {
  submit: string
  busy?: string
  inline?: boolean
  onSubmit: (values: Record<string, string>) => Promise<unknown>
  children?: ReactNode
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    setBusy(true)
    setError('')
    try {
      await props.onSubmit(Object.fromEntries(new FormData(form)) as Record<string, string>)
      form.reset()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className={props.inline ? 'inline' : undefined}>
      {props.children}
      <button disabled={busy}>{busy && props.busy ? props.busy : props.submit}</button>
      {error && <p role="alert">{error}</p>}
    </form>
  )
}
