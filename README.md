<img src="assets/icon.svg" width="64" height="64" alt="">

# ha-executor

A Home Assistant app repository for self-hosting
**[Executor](https://executor.sh)**, which runs your agents' apps (MCP
servers, tools, skills, schedules and workflows) behind one MCP endpoint, on
Home Assistant OS, with optional:

- **Cloudflare Tunnel** to serve it on your own domain or subdomain, and
- **Tailscale Serve/Funnel** to serve it on your tailnet or the internet.

No router ports need to be opened for either.

## Install

[![Add repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fgrikomsn%2Fha-executor)

Or add `https://github.com/grikomsn/ha-executor` under **Settings → Apps →
Install app → ⋮ → Repositories**, then install **Executor**.

## Apps

| App | Description |
| --- | --- |
| [Executor](executor/) | Executor 2.0.0-beta.101 self-host with built-in cloudflared and Tailscale. [Docs](executor/DOCS.md) |

## How it fits together

```text
MCP clients, browsers ─HTTPS─> Cloudflare edge ──tunnel──> cloudflared ────┐
                                                                           ├─> setup gate :4400 ─> Executor 127.0.0.1:4401 ─> /app/data
Tailnet devices ───────HTTPS─> Tailscale Serve (executor.<tailnet>.ts.net) ┘   (all inside one app container)
```

The app's Dockerfile starts from the official
`ghcr.io/usefulsoftwareco/executor-selfhost` image, adds the `tailscale`,
`cloudflared`, `jq` and BusyBox binaries from their official images, and
wraps the upstream entrypoint with
[`run.sh`](executor/rootfs/ha/run.sh), which turns the app's options into
Executor's environment variables. The Supervisor mounts the app's data folder
at `/app/data`, where Executor keeps its database and keys.

A new Executor makes whoever opens it first its owner. Because the tunnels
make the address public from the first start,
[`setup-gate`](executor/setup-gate/), this repository's own small proxy,
stands in front of Executor: until setup is done it asks for a one-time code
that only the app's Log tab shows, and afterwards it just forwards requests.
Executor itself listens on loopback only. The
[smoke test](.github/scripts/smoke_test.sh) checks all of that, including a
full first-run setup through the gate, on every build.

## Releases

Versions follow Executor (`2.0.0-beta.101`). While Executor is in beta, the
beta number is multiplied by 100 and the last two digits count packaging-only
changes: `2.0.0-beta.9501` is Executor 2.0.0-beta.95 with one packaging
change, and Executor 2.0.0-beta.96 becomes `2.0.0-beta.9600`. Once Executor
is stable, a fourth number marks packaging-only changes (`2.0.0.1`). Each release publishes
Cosign-signed `amd64`/`aarch64` images to `ghcr.io/grikomsn/ha-executor` and
a [GitHub release](https://github.com/grikomsn/ha-executor/releases).
Executor and its dependencies are kept current automatically. See
[RELEASING.md](RELEASING.md).

## License and trademarks

The packaging in this repository (Dockerfile, scripts, setup gate,
configuration and docs) is [MIT licensed](LICENSE). The image it builds
contains Executor (MIT, source at
<https://github.com/UsefulSoftwareCo/executor>) and the Debian components the
upstream image ships, plus Tailscale (BSD-3-Clause), cloudflared
(Apache-2.0), jq (MIT) and BusyBox (GPL-2.0, source at
<https://busybox.net/downloads/>).

This is an unofficial community project. It is not affiliated with or endorsed
by the Executor project, Useful Software Co., Tailscale Inc., Cloudflare, Inc.
or the Home Assistant project.

Security issues: see [SECURITY.md](SECURITY.md).
