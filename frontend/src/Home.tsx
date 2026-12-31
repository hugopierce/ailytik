import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, type AuditEntry, type Job, type Me, type Source, type Token, type User } from './api'
import { Field, Form, useApi } from './ui'

const when = (at: string) => new Date(at).toLocaleString()

function List<T>({ of, children }: { of: { data?: T[]; error: string }; children: (item: T) => ReactNode }) {
  const { t } = useTranslation()
  if (of.error) return <p role="alert">{of.error}</p>
  if (!of.data) return <p>{t('common.loading')}</p>
  if (!of.data.length) return <p className="hint">{t('common.none')}</p>
  return <ul>{of.data.map(children)}</ul>
}

export function Home({ me }: { me: Me }) {
  return (
    <main>
      <Sources />
      <Tokens mcpUrl={me.mcp_url} />
      {me.role === 'admin' && (
        <>
          <Sample />
          <Users />
          <Audit />
        </>
      )}
    </main>
  )
}

function Sources() {
  const { t } = useTranslation()
  const sources = useApi<Source[]>('sources', 5000)
  return (
    <section>
      <h2>{t('sources.title')}</h2>
      <p className="hint">{t('sources.hint')}</p>
      <List of={sources}>
        {(s) => <li key={s.id}><span>{s.name}</span><span className={`tag ${s.status}`}>{t(`sources.status.${s.status}`)}</span></li>}
      </List>
    </section>
  )
}

function Tokens({ mcpUrl }: { mcpUrl: string }) {
  const { t } = useTranslation()
  const tokens = useApi<Token[]>('tokens')
  const [command, setCommand] = useState('')
  async function create({ name }: Record<string, string>) {
    const { token } = await api<{ token: string }>('tokens', 'POST', { name })
    setCommand(`claude mcp add --transport http ailytik ${mcpUrl} --header "Authorization: Bearer ${token}"`)
    await tokens.reload()
  }
  return (
    <section>
      <h2>{t('tokens.title')}</h2>
      <p className="hint">{t('tokens.hint')}</p>
      <Form inline submit={t('tokens.create')} onSubmit={create}>
        <Field label={t('tokens.name')} name="name" maxLength={100} required />
      </Form>
      {command && <div role="status"><p>{t('tokens.created')}</p><pre>{command}</pre></div>}
      <List of={tokens}>
        {(k) => (
          <li key={k.id}>
            <span>{k.name}</span>
            <small>{t('tokens.lastUsed', { at: k.last_used_at ? when(k.last_used_at) : t('common.never') })}</small>
            <small>{t('tokens.expires', { at: when(k.expires_at) })}</small>
            <button className="quiet" onClick={() => api(`tokens/${k.id}`, 'DELETE').finally(tokens.reload)}>{t('tokens.revoke')}</button>
          </li>
        )}
      </List>
    </section>
  )
}

function Sample() {
  const { t } = useTranslation()
  const jobs = useApi<Job[]>('jobs', 2000)
  const request = (action: string) => () => api('sample', 'POST', { action }).then(jobs.reload)
  return (
    <section>
      <h2>{t('sample.title')}</h2>
      <p className="hint">{t('sample.hint')}</p>
      <div className="buttons">
        <Form inline submit={t('sample.deploy')} onSubmit={request('deploy')} />
        <Form inline submit={t('sample.stop')} onSubmit={request('stop')} />
      </div>
      <List of={jobs}>
        {(j) => (
          <li key={j.id}>
            <span>{t(`jobs.action.${j.action}`)}</span>
            <span className={`tag ${j.status}`}>{t(`jobs.status.${j.status}`)}</span>
            <small>{when(j.created_at)}</small>
            <small>{j.log}</small>
          </li>
        )}
      </List>
    </section>
  )
}

function Users() {
  const { t } = useTranslation()
  const users = useApi<User[]>('users')
  return (
    <section>
      <h2>{t('users.title')}</h2>
      <Form inline submit={t('users.create')} onSubmit={(values) => api('users', 'POST', values).then(users.reload)}>
        <Field label={t('users.email')} name="email" type="email" required />
        <Field label={t('users.password')} name="password" type="password" autoComplete="new-password" required />
        <label>
          {t('users.role')}
          <select name="role" defaultValue="member">
            <option value="member">{t('users.roles.member')}</option>
            <option value="admin">{t('users.roles.admin')}</option>
          </select>
        </label>
      </Form>
      <List of={users}>
        {(u) => <li key={u.id}><span>{u.email}</span><small>{t(`users.roles.${u.role}`)}</small></li>}
      </List>
    </section>
  )
}

function Audit() {
  const { t } = useTranslation()
  const audit = useApi<AuditEntry[]>('audit', 10000)
  return (
    <section>
      <h2>{t('audit.title')}</h2>
      <List of={audit}>
        {(a) => (
          <li key={a.id}>
            <code>{a.action}</code>
            <span>{a.email ?? t('audit.system')}</span>
            <small>{a.via}</small>
            <small>{when(a.at)}</small>
          </li>
        )}
      </List>
    </section>
  )
}
