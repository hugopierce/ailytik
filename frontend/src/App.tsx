import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, ApiError, type Me } from './api'
import { Connect } from './Connect'
import { Home } from './Home'
import { Field, Form } from './ui'

const BRAND = 'ailytik'

export function App() {
  const { t } = useTranslation()
  const [me, setMe] = useState<Me | null>()
  const [error, setError] = useState('')
  const load = () =>
    api<Me>('me').then(setMe, (e: Error) =>
      e instanceof ApiError && e.status === 401 ? setMe(null) : setError(e.message),
    )
  useEffect(() => void load(), [])

  if (error) return <main className="narrow"><p role="alert">{error}</p></main>
  if (me === undefined) return <main className="narrow">{t('common.loading')}</main>
  if (me === null)
    return (
      <main className="narrow">
        <h1>{BRAND}</h1>
        <section>
          <h2>{t('signIn.title')}</h2>
          <Form submit={t('signIn.submit')} onSubmit={(values) => api('login', 'POST', values).then(load)}>
            <Field label={t('signIn.email')} name="email" type="email" autoComplete="username" required autoFocus />
            <Field label={t('signIn.password')} name="password" type="password" autoComplete="current-password" required />
          </Form>
        </section>
      </main>
    )
  return (
    <>
      <header>
        <strong>{BRAND}</strong>
        <span>{me.email}</span>
        <button className="quiet" onClick={() => api('logout', 'POST').then(() => setMe(null))}>
          {t('nav.signOut')}
        </button>
      </header>
      {window.location.pathname === '/connect' ? <Connect /> : <Home me={me} />}
    </>
  )
}
