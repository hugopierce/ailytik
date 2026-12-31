#!/usr/bin/env bash
# Creates the passwords and the encryption key. Safe to run again: it never replaces them.
set -euo pipefail
cd "$(dirname "$0")"
umask 077

if [ -e .env ] && [ ! -e secrets/ailytik.key ]; then
  echo "secrets/ailytik.key is missing. Restore it from your backup; a new key cannot read the stored secrets." >&2
  exit 1
fi
if [ -e secrets/ailytik.key ] && [ ! -e .env ]; then
  echo ".env is missing but secrets/ailytik.key exists. Restore .env from your backup." >&2
  exit 1
fi
if [ -e .env ]; then
  echo "Already installed; nothing changed."
  exit 0
fi

mkdir -p secrets
openssl rand -base64 32 > secrets/ailytik.key
cat > .env.tmp <<EOF
AILYTIK_PUBLIC_URL=${AILYTIK_PUBLIC_URL:-http://localhost:8080}
AILYTIK_BIND=${AILYTIK_BIND:-127.0.0.1:8080}
AILYTIK_UID=$(id -u)
AILYTIK_GID=$(id -g)
AILYTIK_OWNER_DB_PASSWORD=$(openssl rand -hex 24)
AILYTIK_APP_DB_PASSWORD=$(openssl rand -hex 24)
AILYTIK_DEPLOYER_DB_PASSWORD=$(openssl rand -hex 24)
EOF
mv .env.tmp .env

cat <<'EOF'
Created .env and secrets/ailytik.key.

BACK UP secrets/ailytik.key now, somewhere other than your database backups.
Without it, stored database passwords cannot be recovered.

Next:
  docker compose up -d --build --wait
  docker compose run --rm migrate ailytik create-admin --email you@example.com
EOF
