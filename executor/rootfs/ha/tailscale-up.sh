#!/bin/sh
# Joins the tailnet as its own node and publishes Executor (through the setup
# gate) with Tailscale Serve (tailnet only) or Funnel (public internet), both
# on https://<TS_HOSTNAME>.<tailnet>.ts.net -> http://127.0.0.1:<TS_PORT>.
# Exits 0 once serving; run.sh retries it on failure.
set -u

SOCKET=/tmp/ha/tailscaled.sock
AUTHKEY_FILE=/tmp/ha/tailscale.authkey
ts() { /usr/local/bin/tailscale --socket="$SOCKET" "$@"; }
log() { echo "[tailscale] $*"; }

i=0
until [ -S "$SOCKET" ] && ts version >/dev/null 2>&1; do
  i=$((i + 1))
  [ "$i" -ge 60 ] && { log "tailscaled did not start; turn on 'debug' to see its log"; exit 1; }
  sleep 1
done

if [ "${TS_TAILNET:-false}" = "true" ]; then
  # TUN mode, so that Executor apps can reach tailnet machines. MagicDNS
  # (100.100.100.100) takes over this app's /etc/resolv.conf to resolve
  # *.ts.net names and forwards everything else to the original resolvers.
  # Subnet routes stay off: they could cover Home Assistant's own networks.
  # The image has no iptables, so Tailscale's netfilter rules stay off too.
  set -- up --reset --hostname="$TS_HOSTNAME" --accept-dns=true --accept-routes=false --netfilter-mode=off
else
  set -- up --reset --hostname="$TS_HOSTNAME" --accept-dns=false --accept-routes=false
fi
if [ -s "$AUTHKEY_FILE" ]; then
  set -- "$@" --auth-key="file:$AUTHKEY_FILE"
fi

state="$(ts status --json 2>/dev/null | jq -r '.BackendState // empty')"
if [ "$state" != "Running" ] && [ ! -s "$AUTHKEY_FILE" ]; then
  log "Not logged in and no tailscale_auth_key set: open the login URL below to add this node."
fi
# Blocks until logged in; prints a login URL when interactive login is needed.
ts "$@" || { log "tailscale up failed"; exit 1; }

if [ "${TS_TAILNET:-false}" = "true" ]; then
  i=0
  until grep -q '^nameserver 100\.100\.100\.100' /etc/resolv.conf 2>/dev/null; do
    i=$((i + 1))
    if [ "$i" -ge 15 ]; then
      log "WARNING: MagicDNS did not take over /etc/resolv.conf, so apps can reach tailnet machines by IP only. Is MagicDNS enabled for the tailnet? Turn on 'debug' for tailscaled's log."
      break
    fi
    sleep 1
  done
  [ "$i" -lt 15 ] && log "Tailnet access for apps: on (MagicDNS names like <machine>.<tailnet>.ts.net resolve)"
fi

ts serve reset >/dev/null 2>&1 || true
if [ "$TS_FUNNEL" = "true" ]; then
  log "Enabling Funnel (public internet) on port 443"
  ts funnel --bg --yes "$TS_PORT" || { log "tailscale funnel failed (is Funnel allowed for this node in the tailnet policy?)"; exit 1; }
else
  log "Enabling Serve (tailnet only) on port 443"
  ts serve --bg --yes "$TS_PORT" || { log "tailscale serve failed (are HTTPS certificates enabled for the tailnet?)"; exit 1; }
fi

dns_name="$(ts status --json | jq -r '.Self.DNSName // empty')"
dns_name="${dns_name%.}"
log "Executor reachable at https://$dns_name"
if [ -n "$dns_name" ] && [ "$dns_name" != "${PUBLIC_HOST:-}" ]; then
  log "Note: the 'domain' option is ${PUBLIC_HOST:-unset}, and Executor accepts sign-ins only there."
  log "If Tailscale is how you reach Executor, set 'domain' to $dns_name and restart the app."
fi
