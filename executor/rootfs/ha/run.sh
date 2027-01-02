#!/bin/sh
# Home Assistant wrapper for the official Executor self-host image.
#
# Reads the app options written by the Supervisor, exports the environment
# variables Executor reads, starts the setup gate and the optional
# cloudflared / Tailscale helpers in the background, then execs the upstream
# entrypoint unchanged (it prepares /app/data and drops to the `executor`
# user).
set -eu

# The upstream image has no sed, sleep or date. BusyBox provides them, after
# the image's own tools; Executor itself gets the original PATH back.
ORIG_PATH="$PATH"
export PATH="$PATH:/ha/bin"

DATA=/app/data
OPTIONS="$DATA/options.json"
RUN_DIR=/tmp/ha
# The setup gate listens here; Executor on 127.0.0.1:$PORT (Dockerfile).
GATE_PORT=4400

log() { echo "[ha-executor] $*"; }
die() { echo "[ha-executor] ERROR: $*" >&2; exit 1; }

# opt NAME -> value as text; empty when unset or null. Booleans print true/false.
opt() {
  jq -r --arg k "$1" 'if has($k) and .[$k] != null then .[$k] | tostring else "" end' "$OPTIONS"
}

# forever NAME COMMAND... -> run COMMAND in the background, restarting it
# whenever it exits. The delay doubles (10s up to 5 min) while it keeps failing
# quickly, e.g. with a bad token or no network yet. Executor itself runs in
# the foreground, so the app stops (and the watchdog restarts it) only when
# Executor does.
forever() {
  name="$1"
  shift
  (
    delay=10
    while :; do
      started="$(date +%s)"
      "$@" || true
      [ "$(($(date +%s) - started))" -ge 60 ] && delay=10
      log "$name exited; restarting in ${delay}s"
      sleep "$delay"
      delay=$((delay * 2))
      [ "$delay" -gt 300 ] && delay=300
    done
  ) &
}

[ -f "$OPTIONS" ] || die "$OPTIONS not found. Is this running as a Home Assistant app?"

# The upstream entrypoint hands /app/data to the `executor` user. options.json
# holds the tunnel token, auth keys and SSO secret, so keep it root's alone.
chmod 0600 "$OPTIONS"

# --- Address ---------------------------------------------------------------------
# Executor accepts sign-ins only at BETTER_AUTH_URL: the exact scheme, host and
# port people open.
domain="$(opt domain)"
[ -n "$domain" ] || die "Set 'domain' to the address you will open Executor at, e.g. executor.example.com or executor.tail1234.ts.net."
case "$domain" in
  http://* | https://*) url="$domain" ;;
  *) url="https://$domain" ;;
esac
url="$(printf '%s' "${url%/}" | tr '[:upper:]' '[:lower:]')"
hostport="${url#*://}"
case "$hostport" in
  "" | :* | *[!a-z0-9.:-]*) die "'domain' must be a hostname such as executor.example.com, optionally with a port, and no path." ;;
esac
host="${hostport%%:*}"
case "$url" in
  http://*) log "WARNING: 'domain' uses http://. Browsers then send passwords and session cookies unencrypted." ;;
esac
export BETTER_AUTH_URL="$url"

# --- Fixed choices for running inside Home Assistant -----------------------------
export EXECUTOR_DATA_DIR="$DATA"
# Updates come through Home Assistant. Executor's own notice would show Docker
# commands that don't apply here.
export EXECUTOR_NO_UPDATE_CHECK=1

if [ "$(opt usage_analytics)" = "false" ]; then
  export DO_NOT_TRACK=1
  log "Usage analytics: off"
else
  log "Usage analytics: on (anonymous; turn off 'usage_analytics' to stop them)"
fi

if [ "$(opt allow_private_network)" = "true" ]; then
  export EXECUTOR_APPS_ALLOW_PRIVATE_FETCH=true
  log "Apps may reach private network addresses (allow_private_network)"
else
  export EXECUTOR_APPS_ALLOW_PRIVATE_FETCH=false
fi

# --- OIDC single sign-on (optional) ------------------------------------------------
sso_url="$(opt sso_discovery_url)"
sso_id="$(opt sso_client_id)"
sso_secret="$(opt sso_client_secret)"
sso_domains="$(opt sso_allowed_domains)"
if [ -n "$sso_url$sso_id$sso_secret$sso_domains" ]; then
  [ -n "$sso_url" ] && [ -n "$sso_id" ] && [ -n "$sso_secret" ] && [ -n "$sso_domains" ] ||
    die "For single sign-on set all of 'sso_discovery_url', 'sso_client_id', 'sso_client_secret' and 'sso_allowed_domains', or none."
  case "$sso_url" in
    https://*) ;;
    *) die "'sso_discovery_url' must be an https:// URL." ;;
  esac
  export SSO_DISCOVERY_URL="$sso_url" SSO_CLIENT_ID="$sso_id" SSO_CLIENT_SECRET="$sso_secret" SSO_ALLOWED_DOMAINS="$sso_domains"
  log "Single sign-on: on for $sso_domains (register $url/api/auth/callback/sso with your identity provider)"
else
  log "Single sign-on: off"
fi

# --- Extra environment variables (applied last, so they override) ----------------
extra_proxies=""
count="$(jq '(.env_vars // []) | length' "$OPTIONS")"
i=0
while [ "$i" -lt "$count" ]; do
  name="$(jq -r ".env_vars[$i].name" "$OPTIONS")"
  value="$(jq -r ".env_vars[$i].value" "$OPTIONS")"
  case "$name" in
    "" | [0-9]* | *[!A-Za-z0-9_]*) die "env_vars: invalid variable name '$name'" ;;
    HOST | PORT | PATH | EXECUTOR_DATA_DIR | EXECUTOR_RUNTIME_DIR) die "env_vars: $name is set by the app and can't be changed." ;;
    BETTER_AUTH_URL) die "env_vars: set BETTER_AUTH_URL with the 'domain' option instead." ;;
    EXECUTOR_TRUSTED_PROXIES) extra_proxies="$value" ;;
    *) export "$name=$value" ;;
  esac
  log "env_vars: set $name"
  i=$((i + 1))
done

# The setup gate connects from loopback and appends each client's address to
# X-Forwarded-For; only it may set that header. Addresses from env_vars are
# added to it, not put in its place.
export EXECUTOR_TRUSTED_PROXIES="127.0.0.1,::1${extra_proxies:+,$extra_proxies}"

# --- Helper programs -----------------------------------------------------------------
mkdir -p "$RUN_DIR"
chmod 0700 "$RUN_DIR"
rm -f "$RUN_DIR"/cloudflared.token "$RUN_DIR"/tailscale.authkey

# Always on: until the first-run setup is done it asks for the code it prints
# in this log, so nobody else can claim a new Executor; then it only forwards.
# It needs no root, so it runs as the same user as Executor, switched to the
# way the upstream entrypoint does it (the image has no gosu).
forever setup-gate executor-host run-as executor /usr/local/bin/setup-gate ":$GATE_PORT" "http://127.0.0.1:$PORT" "$url"

tunnel_token="$(opt cloudflare_tunnel_token)"
if [ -n "$tunnel_token" ]; then
  (umask 077 && printf '%s' "$tunnel_token" > "$RUN_DIR/cloudflared.token")
  # In a container cloudflared serves its metrics on every address, which
  # other apps on the Supervisor's network could read. Keep them on loopback.
  forever cloudflared /usr/local/bin/cloudflared tunnel --no-autoupdate --metrics 127.0.0.1:0 run --token-file "$RUN_DIR/cloudflared.token"
  log "Cloudflare Tunnel: enabled (point the tunnel's public hostname at http://localhost:$GATE_PORT)"
else
  log "Cloudflare Tunnel: disabled"
fi

if [ "$(opt tailscale)" = "true" ]; then
  mkdir -p "$DATA/tailscale"
  chmod 0700 "$DATA/tailscale"
  ts_auth_key="$(opt tailscale_auth_key)"
  if [ -n "$ts_auth_key" ]; then
    (umask 077 && printf '%s' "$ts_auth_key" > "$RUN_DIR/tailscale.authkey")
  fi
  ts_hostname="$(opt tailscale_hostname)"
  ts_funnel="$(opt tailscale_funnel)"
  # Userspace networking only carries Serve/Funnel into Executor. With
  # tailnet access the node gets a TUN interface (tailscale0) and MagicDNS,
  # so Executor apps can also reach tailnet machines by their *.ts.net names.
  if [ "$(opt tailscale_tailnet_access)" = "true" ]; then
    ts_tailnet=true
    [ -c /dev/net/tun ] || die "/dev/net/tun is missing; 'tailscale_tailnet_access' needs it."
    ts_tun=tailscale0
  else
    ts_tailnet=false
    ts_tun=userspace-networking
  fi
  # tailscaled is chatty; its own log only goes to the Log tab when debugging.
  if [ "$(opt debug)" = "true" ]; then ts_log=/proc/self/fd/1; else ts_log=/dev/null; fi
  # shellcheck disable=SC2016 # $1..$3 are expanded by the inner sh
  forever tailscaled sh -c 'exec /usr/local/bin/tailscaled --tun="$3" --statedir="$2" --socket=/tmp/ha/tailscaled.sock >"$1" 2>&1' tailscaled "$ts_log" "$DATA/tailscale" "$ts_tun"
  (
    until TS_HOSTNAME="${ts_hostname:-executor}" TS_FUNNEL="${ts_funnel:-false}" TS_TAILNET="$ts_tailnet" TS_PORT="$GATE_PORT" PUBLIC_HOST="$host" /ha/tailscale-up.sh; do
      log "Tailscale setup failed; retrying in 30s"
      sleep 30
    done
  ) &
  log "Tailscale: enabled as '${ts_hostname:-executor}' (funnel: ${ts_funnel:-false}, tailnet access for apps: $ts_tailnet)"
  if [ "$ts_tailnet" = "true" ] && [ "$(opt allow_private_network)" != "true" ]; then
    log "WARNING: 'tailscale_tailnet_access' is on but 'allow_private_network' is off, so Executor still blocks apps from tailnet (100.x) addresses."
  fi
else
  [ "$(opt tailscale_tailnet_access)" = "true" ] && log "'tailscale_tailnet_access' does nothing while 'tailscale' is off."
  log "Tailscale: disabled"
fi

log "Starting Executor for $url"
export PATH="$ORIG_PATH"
exec /usr/local/bin/executor-entrypoint executor-host serve
