#!/bin/sh
# Starts the image the way the Supervisor does (the app's data folder at
# /app/data, with options.json in it) and checks what the packaging relies on:
# above all that the setup gate keeps a new Executor's first-run setup behind
# the code it prints in the log, that Executor itself can't be reached past
# the gate, and that the gate opens for good once setup is done.
#
# Usage: smoke_test.sh IMAGE
set -eu

image="$1"
name=ha-executor-smoke
host=executor.example.test
origin="https://$host"
port="${SMOKE_PORT:-14400}"
base="http://127.0.0.1:$port"
jar="$(mktemp)"

cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm -f "$name" >/dev/null 2>&1 || true
}
fail() {
  echo "FAIL: $*" >&2
  docker logs "$name" 2>&1 | tail -n 80 >&2 || true
  cleanup
  rm -f "$jar"
  exit 1
}
# status ARGS... -> the HTTP status of a curl request to the gate.
status() { curl -s -o /dev/null -w '%{http_code}' --max-time 40 "$@" || true; }
# expect CODE DESCRIPTION CURL-ARGS...
expect() {
  want="$1"
  what="$2"
  shift 2
  got="$(status "$@")"
  [ "$got" = "$want" ] || fail "$what: got ${got:-no answer}, expected $want"
  echo "ok: $what ($got)"
}
# wait_log PATTERN SECONDS DESCRIPTION
wait_log() {
  i=0
  until docker logs "$name" 2>&1 | grep -q "$1"; do
    i=$((i + 1))
    [ "$i" -ge "$2" ] && fail "$3"
    sleep 1
  done
}

cleanup
docker run --rm -i -v "$name:/app/data" --entrypoint sh "$image" -c 'cat > /app/data/options.json' <<EOF
{"domain":"$host","usage_analytics":false,"allow_private_network":false,"cloudflare_tunnel_token":"","tailscale":false,"tailscale_hostname":"executor","tailscale_funnel":false,"tailscale_tailnet_access":false,"debug":false,"env_vars":[{"name":"EXECUTOR_CATALOG_URL","value":"off"}]}
EOF
docker run -d --init --name "$name" -v "$name:/app/data" -p "127.0.0.1:$port:4400" "$image" >/dev/null

# First boot creates the database, which takes a while on a slow runner.
i=0
until [ "$(status "$base/health")" = "200" ]; do
  i=$((i + 1))
  [ "$i" -ge 150 ] && fail "Executor did not answer /health through the gate"
  docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null | grep -q true || fail "the container stopped"
  sleep 2
done
echo "ok: /health answers through the gate after ~$((i * 2))s"

docker exec "$name" executor-host health || fail "the image's HEALTHCHECK command fails"
echo "ok: the image's HEALTHCHECK command passes"

listening="$(docker exec "$name" /ha/bin/netstat -ltn)"
printf '%s\n' "$listening" | grep -q ' 127\.0\.0\.1:4401 ' || fail "Executor is not listening on 127.0.0.1:4401: $listening"
if printf '%s\n' "$listening" | grep -E ' (0\.0\.0\.0|::|\[::\]):4401 ' >/dev/null; then
  fail "Executor listens on every address, not only loopback: $listening"
fi
echo "ok: Executor listens on loopback only"

user="$(docker exec "$name" /ha/bin/ps -o user,args | grep 'executor-host serve' | grep -v grep | head -n 1 | cut -d ' ' -f 1)"
[ "$user" = "executor" ] || fail "executor-host runs as '${user:-nobody}', expected executor"
mode="$(docker exec "$name" stat -c '%a %U' /app/data/options.json)"
[ "$mode" = "600 root" ] || fail "options.json is '$mode', expected '600 root'"
echo "ok: Executor runs as executor, and options.json is root's alone"

wait_log '^\[setup-gate\]   setup code: ' 30 "the gate printed no setup code"
code="$(docker logs "$name" 2>&1 | sed -n 's/^\[setup-gate\]   setup code: \([A-Z0-9-]*\)$/\1/p' | tail -n 1)"
echo "ok: the log shows a setup code"

expect 403 "the dashboard is gated" "$base/"
curl -s --max-time 40 "$base/" | grep -q 'setup code' || fail "the gate page does not ask for the setup code"
expect 403 "the setup API is gated" -X POST -H 'Content-Type: application/json' -H "Origin: $origin" -d '{}' "$base/api/auth/self-host/setup"
expect 403 "the MCP endpoint is gated" -X POST "$base/mcp"
expect 403 "a wrong code is refused" -c "$jar" -d code=WRONG-CODE-0000 "$base/.ha-setup-gate"
grep -q ha_executor_setup "$jar" && fail "a wrong code got a cookie"
expect 303 "the right code is accepted" -c "$jar" -d "code=$code" "$base/.ha-setup-gate"
grep -q 'ha_executor_setup' "$jar" || fail "the right code got no cookie"
echo "ok: the right code gets a cookie"

config="$(curl -sf --max-time 40 -b "$jar" "$base/api/auth/self-host/config")" || fail "with the cookie, /api/auth/self-host/config fails"
printf '%s' "$config" | jq -e '.setup == true' >/dev/null || fail "Executor reports no setup needed: $config"
echo "ok: with the cookie, requests reach Executor ($config)"

body='{"name":"CI","email":"ci@example.test","password":"smoke-test-password","organizationName":"CI"}'
expect 200 "first-run setup through the gate" -b "$jar" -X POST -H 'Content-Type: application/json' -H "Origin: $origin" -d "$body" "$base/api/auth/self-host/setup"
wait_log '^\[setup-gate\] Setup is done' 15 "the gate did not open after setup"
config="$(curl -sf --max-time 40 "$base/api/auth/self-host/config")" || fail "after setup the gate still blocks requests without the cookie"
printf '%s' "$config" | jq -e '.setup == false' >/dev/null || fail "Executor still reports setup needed: $config"
echo "ok: after setup the gate forwards everything ($config)"

docker restart "$name" >/dev/null
i=0
until [ "$(status "$base/api/auth/self-host/config")" = "200" ]; do
  i=$((i + 1))
  [ "$i" -ge 90 ] && fail "after a restart the gate does not open"
  sleep 2
done
docker logs "$name" 2>&1 | grep -q '^\[setup-gate\] Executor is already set up' || fail "after a restart the gate did not see that setup is done"
[ "$(docker logs "$name" 2>&1 | grep -c '^\[setup-gate\]   setup code: ')" = 1 ] || fail "after setup, a restart printed a new setup code"
echo "ok: after a restart the gate opens without a new code, and the data is kept"

cleanup
rm -f "$jar"
echo "All checks passed."
