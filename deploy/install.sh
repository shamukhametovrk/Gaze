#!/usr/bin/env bash
set -Eeuo pipefail

REPO="${GAZE_REPO_ARCHIVE:-https://github.com/shamukhametovrk/Gaze/archive/refs/heads/main.tar.gz}"
ROOT="${GAZE_HOME:-/opt/gaze}"
CONFIG="${GAZE_CONFIG_DIR:-/etc/gaze}"
DATA="${GAZE_DATA_DIR:-/var/lib/gaze}"
BIN="${GAZE_BIN_DIR:-/usr/local/bin}"
port="${API_PORT:-}"

die() { printf 'gaze installer: %s\n' "$*" >&2; exit 1; }
[[ "$(uname -s)" == Linux ]] || die "Linux is required."
command -v docker >/dev/null || die "Docker is required. Install Docker and Compose first."
docker compose version >/dev/null 2>&1 || die "Docker Compose plugin is required."
[[ "$(id -u)" == 0 ]] || die "Run this installer as root (for example: sudo bash install.sh)."
command -v curl >/dev/null || die "curl is required."
[[ -r /dev/tty ]] || die "An interactive terminal is required for the port and password prompts."
exec 3</dev/tty

# The management command uses a tiny Python runtime for safe config editing and
# encrypted backup verification; bootstrap it so Docker is the only manual prerequisite.
if ! command -v python3 >/dev/null; then
  if command -v apt-get >/dev/null; then apt-get update && apt-get install -y python3 python3-venv python3-pip
  elif command -v dnf >/dev/null; then dnf install -y python3 python3-pip
  elif command -v yum >/dev/null; then yum install -y python3 python3-pip
  else die "Python 3 is missing and no supported package manager (apt, dnf, yum) was found."; fi
fi
PYTHON=python3
if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,8) else 1)'; then
  if command -v apt-get >/dev/null; then apt-get update && apt-get install -y python3.10 python3.10-venv
  else die "Python 3.8 or newer is required for the management command."; fi
  command -v python3.10 >/dev/null || die "Python 3.10 installation failed."
  PYTHON=python3.10
fi

mkdir -p "$ROOT" "$CONFIG" "$DATA/auth" "$DATA/clickhouse" "$BIN"
chmod 700 "$CONFIG"
chmod 750 "$DATA" "$DATA/auth" "$DATA/clickhouse"
if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  if ! "$PYTHON" -m venv "$ROOT/.venv" 2>/dev/null; then
    if command -v apt-get >/dev/null; then apt-get update && apt-get install -y python3-venv
    else die "Python venv support is required (install the python3-venv package)."; fi
    "$PYTHON" -m venv "$ROOT/.venv"
  fi
fi
"$ROOT/.venv/bin/python" -m pip --disable-pip-version-check install --only-binary=pyarrow 'cryptography>=43,<47' 'pyarrow>=14,<24'
tmp="$(mktemp -d)"
bootstrap_password_used=0
cleanup() {
  rm -rf "$tmp"
  # A signal or failed bootstrap must never leave the one-time password on disk.
  if [[ -f "$CONFIG/gaze.env" ]]; then
    sed -i '/^INITIAL_PASSWORD=/d' "$CONFIG/gaze.env"
    chmod 600 "$CONFIG/gaze.env"
  fi
  if [[ "$bootstrap_password_used" == 1 && -f "$ROOT/docker-compose.yml" && -f "$CONFIG/gaze.env" ]]; then
    docker compose --project-name gaze --project-directory "$ROOT" -f "$ROOT/docker-compose.yml" --env-file "$CONFIG/gaze.env" stop >/dev/null 2>&1 || true
    docker compose --project-name gaze --project-directory "$ROOT" -f "$ROOT/docker-compose.yml" --env-file "$CONFIG/gaze.env" rm -sf api >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT
curl --fail --location --silent --show-error "$REPO" -o "$tmp/repo.tar.gz" || die "Could not download Gaze source over HTTPS."
tar -xzf "$tmp/repo.tar.gz" -C "$tmp" --wildcards '*/deploy/*' '*/docker-compose.yml'
source_dir="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -n1)"
[[ -f "$source_dir/docker-compose.yml" ]] || die "Downloaded archive has no Gaze compose configuration."
[[ -f "$source_dir/deploy/VERSION" ]] || die "Downloaded archive has no Gaze version file."
export GAZE_HOME="$ROOT" GAZE_CONFIG_DIR="$CONFIG" GAZE_DATA_DIR="$DATA" GAZE_BIN_DIR="$BIN"
# Resolve the server independently of the bootstrap CLI. Preserve the installed
# version on retries and when restoring a retained configuration.
"$ROOT/.venv/bin/python" -I - "$source_dir" >"$tmp/selection" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from deploy import gaze, images, release

values = gaze.config() if gaze.ENV.exists() else {}
api = values.get("GAZE_API_IMAGE")
db = values.get("CLICKHOUSE_IMAGE")
version = values.get("GAZE_VERSION")
if api == "gaze-api:local" and gaze.COMPOSE.exists():
    # Leave existing source installations on their current build until gaze update.
    sys.exit(0)
if not api or api == "gaze-api:local" or not db or not version:
    selected = release.resolve_update("0.0.0", int(values.get("GAZE_SCHEMA_VERSION", "1")),
                                      required_version=version)
    if not selected:
        sys.exit("No compatible stable Gaze release found. No local build was attempted.")
    api, db = selected.images["api"], selected.images["clickhouse"]
    version = selected.version
for reference in (api, db):
    images.pull(gaze.CONFIG, reference)
if values and values.get("GAZE_API_IMAGE") == "gaze-api:local":
    with (gaze.CONFIG / "managed-images").open("a") as ledger:
        ledger.write("gaze-api:local\n")
if values and (api != values.get("GAZE_API_IMAGE") or db != values.get("CLICKHOUSE_IMAGE")
               or version != values.get("GAZE_VERSION")):
    values.update(GAZE_API_IMAGE=api, CLICKHOUSE_IMAGE=db, GAZE_VERSION=version)
    gaze.save_config(values)
print(version, api, db)
PY
if [[ ! -f "$CONFIG/gaze.env" ]]; then
  read -r version api_image db_image < "$tmp/selection"
fi
if [[ ! -f "$ROOT/docker-compose.yml" ]]; then
  cp -a "$source_dir/deploy" "$ROOT/"
  cp "$source_dir/docker-compose.yml" "$ROOT/"
fi
cat >"$BIN/gaze" <<EOF
#!/bin/sh
export GAZE_HOME="$ROOT"
export GAZE_CONFIG_DIR="$CONFIG"
export GAZE_DATA_DIR="$DATA"
export GAZE_BIN_DIR="$BIN"
exec "$ROOT/.venv/bin/python" "$ROOT/deploy/gaze" "\$@"
EOF
chmod 755 "$BIN/gaze"

if [[ ! -f "$CONFIG/gaze.env" ]]; then
  while true; do
    read -r -u 3 -p "Local port [8000]: " port
    port="${port:-8000}"
    if [[ "$port" =~ ^[0-9]+$ ]] && ((port >= 1 && port <= 65535)); then
      if "$PYTHON" - "$port" <<'PY'
import socket,sys
s=socket.socket()
try: s.bind(('127.0.0.1',int(sys.argv[1])))
except OSError: raise SystemExit(1)
finally: s.close()
PY
      then break; fi
      echo "Port $port is already in use on 127.0.0.1." >&2
    else echo "Enter a port from 1 to 65535." >&2; fi
  done
  while true; do
    read -r -s -u 3 -p "Initial password (15–128 characters): " password; echo
    read -r -s -u 3 -p "Confirm password: " confirm; echo
    [[ "$password" == "$confirm" ]] || { echo "Passwords do not match." >&2; continue; }
    length="$(printf '%s' "$password" | "$PYTHON" -c 'import sys; print(len(sys.stdin.read()))')"
    ((length >= 15 && length <= 128)) || { echo "Password must contain 15 to 128 Unicode code points." >&2; continue; }
    break
  done
  escaped_password="$(printf '%s' "$password" | "$PYTHON" -c 'import json,sys; print(json.dumps(sys.stdin.read(), ensure_ascii=False))')"
  printf '%s\n' \
    "API_PORT=$port" \
    "GAZE_DATA_DIR=$DATA" \
    "GAZE_AUTH_STORAGE=$DATA/auth" \
    "GAZE_CLICKHOUSE_STORAGE=$DATA/clickhouse" \
    "GAZE_ENV_FILE=$CONFIG/gaze.env" \
    "GAZE_API_IMAGE=$api_image" \
    "GAZE_VERSION=$version" \
    'GAZE_SCHEMA_VERSION=1' \
    "CLICKHOUSE_IMAGE=$db_image" \
    'COOKIE_SECURE=true' \
    'COOKIE_NAME=gaze_session' \
    'COOKIE_PATH=/api' \
    'CLICKHOUSE_DB=gaze' \
    'CLICKHOUSE_USER=default' \
    'CLICKHOUSE_PASSWORD=' \
    "INITIAL_PASSWORD=$escaped_password" >"$CONFIG/gaze.env"
  chmod 600 "$CONFIG/gaze.env"
  bootstrap_password_used=1
  unset password confirm escaped_password
fi

# A failed first boot removes the temporary bootstrap secret. A retry asks for
# it again and existing accounts are never overwritten by the backend.
has_owner=0
if [[ -f "$DATA/auth/gaze.sqlite3" ]] && "$PYTHON" - "$DATA/auth/gaze.sqlite3" <<'PY'
import sqlite3,sys
try:
    db=sqlite3.connect(sys.argv[1])
    raise SystemExit(0 if db.execute("SELECT 1 FROM owner_account WHERE owner_id=1").fetchone() else 1)
except sqlite3.Error: raise SystemExit(1)
PY
then has_owner=1; fi
if [[ "$has_owner" == 0 ]] && ! grep -q '^INITIAL_PASSWORD=' "$CONFIG/gaze.env"; then
  while true; do
    read -r -s -u 3 -p "Initial password (15–128 characters): " password; echo
    read -r -s -u 3 -p "Confirm password: " confirm; echo
    [[ "$password" == "$confirm" ]] || { echo "Passwords do not match." >&2; continue; }
    length="$(printf '%s' "$password" | "$PYTHON" -c 'import sys; print(len(sys.stdin.read()))')"
    ((length >= 15 && length <= 128)) || { echo "Password must contain 15 to 128 Unicode code points." >&2; continue; }
    escaped_password="$(printf '%s' "$password" | "$PYTHON" -c 'import json,sys; print(json.dumps(sys.stdin.read(), ensure_ascii=False))')"
    printf 'INITIAL_PASSWORD=%s\n' "$escaped_password" >>"$CONFIG/gaze.env"
    chmod 600 "$CONFIG/gaze.env"
    bootstrap_password_used=1
    unset password confirm escaped_password
    break
  done
fi

"$BIN/gaze" start || die "Gaze failed to start; existing data is preserved."
if ! "$BIN/gaze" status; then
  docker compose --project-name gaze --project-directory "$ROOT" -f "$ROOT/docker-compose.yml" --env-file "$CONFIG/gaze.env" stop || true
  sed -i '/^INITIAL_PASSWORD=/d' "$CONFIG/gaze.env"
  die "Gaze failed health verification. Data is preserved; rerun the installer after resolving the error."
fi
# On a new database the API seeds the account synchronously. Removing this field
# prevents the bootstrap credential from remaining on disk; subsequent starts
# work because Settings only requires it for a fresh database.
sed -i '/^INITIAL_PASSWORD=/d' "$CONFIG/gaze.env"
chmod 600 "$CONFIG/gaze.env"
if [[ "$bootstrap_password_used" == 1 ]]; then
  # The first container still has its bootstrap environment. Replace it now
  # so Docker no longer retains the one-time password in container metadata.
  docker compose --project-name gaze --project-directory "$ROOT" -f "$ROOT/docker-compose.yml" --env-file "$CONFIG/gaze.env" up -d --no-build --force-recreate api \
    || die "Account was created, but the API could not restart without its bootstrap secret."
  "$BIN/gaze" status || die "API did not pass health verification after removing the bootstrap secret."
  bootstrap_password_used=0
fi
port="$(sed -n 's/^API_PORT=//p' "$CONFIG/gaze.env" | head -n1)"
printf '\nGaze is ready at http://127.0.0.1:%s\n' "$port"
printf 'Configure your reverse proxy to use that local address. Manage Gaze with: gaze status|stop|start|help\n'
