-- Global tables: no tenant data, not covered by row level security.
CREATE TABLE tenants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL UNIQUE CHECK (email = lower(email)),
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- How a user signs in. Kept apart from users so a Google account can be linked later.
CREATE TABLE identities (
  provider text NOT NULL,
  subject text NOT NULL,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  password_hash text,
  PRIMARY KEY (provider, subject)
);

CREATE TABLE sessions (
  token_hash bytea PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  tenant_id uuid NOT NULL REFERENCES tenants ON DELETE CASCADE,
  expires_at timestamptz NOT NULL
);

CREATE TABLE login_failures (
  email text NOT NULL,
  at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON login_failures (email, at);

CREATE TABLE system_settings (key text PRIMARY KEY, value bytea NOT NULL);

-- Tenant tables.
CREATE FUNCTION current_tenant() RETURNS uuid LANGUAGE sql STABLE
  AS $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$;
CREATE FUNCTION current_app_user() RETURNS uuid LANGUAGE sql STABLE
  AS $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$;

CREATE TABLE memberships (
  tenant_id uuid NOT NULL REFERENCES tenants ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  role text NOT NULL CHECK (role IN ('admin', 'member')),
  PRIMARY KEY (tenant_id, user_id)
);

CREATE TABLE mcp_tokens (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  name text NOT NULL,
  token_hash bytea NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  last_used_at timestamptz,
  revoked_at timestamptz
);

CREATE TABLE data_sources (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants ON DELETE CASCADE,
  name text NOT NULL,
  type text NOT NULL CHECK (type IN ('postgres')),
  status text NOT NULL DEFAULT 'awaiting_credentials' CHECK (status IN ('awaiting_credentials', 'connected')),
  sealed_credentials bytea,
  created_by uuid NOT NULL REFERENCES users,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, name),
  UNIQUE (tenant_id, id)
);

CREATE TABLE credential_links (
  token_hash bytea PRIMARY KEY,
  tenant_id uuid NOT NULL,
  source_id uuid NOT NULL,
  expires_at timestamptz NOT NULL,
  used_at timestamptz,
  FOREIGN KEY (tenant_id, source_id) REFERENCES data_sources (tenant_id, id) ON DELETE CASCADE
);

CREATE TABLE audit_log (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants ON DELETE CASCADE,
  at timestamptz NOT NULL DEFAULT now(),
  user_id uuid REFERENCES users ON DELETE SET NULL,
  via text NOT NULL CHECK (via IN ('web', 'mcp', 'cli')),
  action text NOT NULL,
  details jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ON audit_log (tenant_id, id DESC);

-- Work for the deployer. `action` is deliberately not constrained here: the
-- deployer must refuse what it does not know, whatever reaches this table.
CREATE TABLE jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants ON DELETE CASCADE,
  app_id uuid NOT NULL,
  action text NOT NULL,
  revision text NOT NULL,
  created_by uuid REFERENCES users ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
  attempts int NOT NULL DEFAULT 0,
  started_at timestamptz,
  finished_at timestamptz,
  error_code text,
  log text NOT NULL DEFAULT ''
);
CREATE INDEX ON jobs (created_at) WHERE status IN ('pending', 'running');

CREATE FUNCTION notify_job() RETURNS trigger LANGUAGE plpgsql
  AS $$ BEGIN NOTIFY ailytik_jobs; RETURN NULL; END $$;
CREATE TRIGGER jobs_notify AFTER INSERT ON jobs FOR EACH STATEMENT EXECUTE FUNCTION notify_job();

-- Not FORCEd: the owner only runs migrations and owns resolve_mcp_token below.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['memberships','mcp_tokens','data_sources','credential_links','audit_log','jobs'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant ON %I TO ailytik_app USING (tenant_id = current_tenant()) WITH CHECK (tenant_id = current_tenant())', t);
  END LOOP;
END $$;

-- Sign-in happens before a tenant is chosen: a user may read their own memberships.
CREATE POLICY own ON memberships FOR SELECT TO ailytik_app USING (user_id = current_app_user());
-- The deployer serves every tenant, but only this one table.
CREATE POLICY deployer ON jobs TO ailytik_deployer USING (true) WITH CHECK (true);

-- An MCP token identifies its tenant, so it has to be resolved without one.
CREATE FUNCTION resolve_mcp_token(hash bytea)
  RETURNS TABLE (token_id uuid, tenant_id uuid, user_id uuid)
  LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public
  AS $$
    UPDATE public.mcp_tokens t SET last_used_at = now()
    FROM public.memberships m
    WHERE t.token_hash = hash AND t.revoked_at IS NULL AND t.expires_at > now()
      AND m.tenant_id = t.tenant_id AND m.user_id = t.user_id
    RETURNING t.id, t.tenant_id, t.user_id
  $$;
REVOKE ALL ON FUNCTION resolve_mcp_token(bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_mcp_token(bytea) TO ailytik_app;

GRANT USAGE ON SCHEMA public TO ailytik_app, ailytik_deployer;
GRANT SELECT ON tenants, system_settings TO ailytik_app;
GRANT INSERT ON system_settings TO ailytik_app;
GRANT SELECT, INSERT ON users, identities TO ailytik_app;
GRANT SELECT, INSERT, DELETE ON sessions, login_failures TO ailytik_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON memberships, data_sources, credential_links TO ailytik_app;
GRANT SELECT, INSERT, UPDATE ON mcp_tokens TO ailytik_app;
-- The app can add to the audit log and the job table but not rewrite them.
GRANT SELECT, INSERT ON audit_log, jobs TO ailytik_app;
GRANT SELECT ON jobs TO ailytik_deployer;
GRANT UPDATE (status, attempts, started_at, finished_at, error_code, log) ON jobs TO ailytik_deployer;
