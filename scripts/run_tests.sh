#!/usr/bin/env bash
set -euo pipefail

container="erp-test-postgres"
repository_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
python="$repository_root/.venv/bin/python"

if [[ ! -x "$python" ]]; then
  echo "Project virtual-environment Python was not found." >&2
  exit 1
fi

running="$(docker ps --filter "name=$container" --format '{{.Names}}')"
if ! grep -Fxq "$container" <<<"$running"; then
  docker start "$container" >/dev/null
fi

bindings="$(docker port "$container" 5432/tcp)"
if [[ -z "$bindings" ]]; then
  echo "The local PostgreSQL container must publish host port 5433." >&2
  exit 1
fi
while IFS= read -r binding; do
  if [[ "${binding##*:}" != "5433" ]]; then
    echo "The local PostgreSQL container must publish host port 5433." >&2
    exit 1
  fi
done <<<"$bindings"

container_environment="$(docker inspect "$container" --format '{{range .Config.Env}}{{println .}}{{end}}')"
postgres_user=""
postgres_password=""
postgres_database=""
while IFS= read -r entry; do
  case "$entry" in
    POSTGRES_USER=*) postgres_user="${entry#POSTGRES_USER=}" ;;
    POSTGRES_PASSWORD=*) postgres_password="${entry#POSTGRES_PASSWORD=}" ;;
    POSTGRES_DB=*) postgres_database="${entry#POSTGRES_DB=}" ;;
  esac
done <<<"$container_environment"
unset container_environment entry

if [[ -z "$postgres_user" || -z "$postgres_password" || -z "$postgres_database" ]]; then
  echo "The local PostgreSQL container is missing required credentials." >&2
  exit 1
fi

database_url="$(
  PG_TEST_USER="$postgres_user" \
  PG_TEST_PASSWORD="$postgres_password" \
  PG_TEST_DATABASE="$postgres_database" \
    "$python" -c 'import os; from urllib.parse import quote; print("postgresql+psycopg2://" + quote(os.environ["PG_TEST_USER"], safe="") + ":" + quote(os.environ["PG_TEST_PASSWORD"], safe="") + "@localhost:5433/" + quote(os.environ["PG_TEST_DATABASE"], safe=""))'
)"
unset postgres_user postgres_password postgres_database

cd "$repository_root"
DATABASE_URL="$database_url" "$python" -m alembic upgrade head
DATABASE_URL="$database_url" "$python" -m pytest -q "$@"
