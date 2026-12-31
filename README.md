# ailytik

Lets your own AI agent turn data into deployed applications, in your own environment.

Status: phase 0. The skeleton works; datasets and applications are not built yet.
Plan and decisions (in Traditional Chinese): [docs/plan.md](docs/plan.md), [docs/decisions.md](docs/decisions.md).

## Install

Needs Docker with Compose, and `openssl`.

```sh
./install.sh                       # once: creates .env and secrets/ailytik.key
docker compose up -d --build --wait
docker compose run --rm migrate ailytik create-admin --email you@example.com
```

Open http://localhost:8080, sign in, and create a token under **Agent access**. It shows the
command that connects Claude Code.

**Back up `secrets/ailytik.key`**, away from your database backups. Without it, stored database
passwords cannot be recovered.

ailytik listens on this computer only. To open it to others, put a TLS proxy in front and set
`AILYTIK_PUBLIC_URL` in `.env` to its https address.

## Layout

| Path | What it is |
|---|---|
| `backend/` | Main service: web API, MCP server, background work |
| `frontend/` | React interface; all text is in `src/locales` |
| `deployer/` | The only service that controls Docker; takes jobs from Postgres |
| `e2e/` | Acceptance checks against real containers |

## Test

```sh
(cd backend && uv run pytest)
(cd deployer && uv run pytest)
(cd frontend && npm ci && npm run lint && npm run build)
(cd backend && uv run python ../e2e/check.py)   # separate installation, removed afterwards
```
