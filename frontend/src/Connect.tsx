import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from './api'
import { Field, Form } from './ui'

const SSL_MODES = ['prefer', 'require', 'verify-full', 'disable'] as const

export function Connect() {
  const { t } = useTranslation()
  const [token] = useState(() => window.location.hash.slice(1))
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)
  useEffect(() => {
    api<{ name: string }>('connect/describe', 'POST', { token }).then((s) => setName(s.name), (e: Error) => setError(e.message))
  }, [token])

  async function submit(values: Record<string, string>) {
    await api('connect', 'POST', { ...values, port: Number(values.port), token })
    window.history.replaceState(null, '', '/connect')
    setDone(true)
  }

  if (error) return <main className="narrow"><p role="alert">{error}</p></main>
  if (!name) return <main className="narrow">{t('common.loading')}</main>
  if (done) return <main className="narrow"><p role="status">{t('connect.done', { name })}</p></main>
  return (
    <main className="narrow">
      <section>
        <h2>{t('connect.title', { name })}</h2>
        <p className="hint">{t('connect.hint')}</p>
        <Form submit={t('connect.submit')} busy={t('connect.testing')} onSubmit={submit}>
          <Field label={t('connect.host')} name="host" required autoFocus />
          <Field label={t('connect.port')} name="port" type="number" min={1} max={65535} defaultValue={5432} required />
          <Field label={t('connect.database')} name="database" required />
          <Field label={t('connect.user')} name="user" autoComplete="off" required />
          <Field label={t('connect.password')} name="password" type="password" autoComplete="new-password" />
          <label>
            {t('connect.sslmode')}
            <select name="sslmode">
              {SSL_MODES.map((mode) => <option key={mode} value={mode}>{t(`connect.sslmodes.${mode}`)}</option>)}
            </select>
          </label>
        </Form>
      </section>
    </main>
  )
}
