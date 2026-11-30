# Security policy

This repository packages Executor as a Home Assistant app. Executor holds the
credentials of every account its apps use, so please report security problems
privately.

## What to report here

Problems in this repository's own code: the [Dockerfile](executor/Dockerfile),
the wrapper scripts in [`executor/rootfs/ha/`](executor/rootfs/ha/), the
[setup gate](executor/setup-gate/), and the app configuration. For example:

- A way to reach a new Executor's first-run setup, or anything else but
  `/health`, without the setup code, or to learn the code other than from the
  app's log.
- A way to reach Executor past the setup gate, or to make Executor take a
  client address from `X-Forwarded-For` that the gate didn't add.
- Secrets leaking into logs (tunnel token, Tailscale auth key, SSO client
  secret) or readable by the `executor` user.
- Wrong file permissions, or Tailscale or Cloudflare settings that expose more
  than the docs say.

Report them through
[GitHub private vulnerability reporting](https://github.com/grikomsn/ha-executor/security/advisories/new).
Please don't open a public issue.

## What to report upstream

- Executor: <https://github.com/UsefulSoftwareCo/executor/security/advisories/new>
  or security@executor.sh
- Tailscale: <https://tailscale.com/security>
- cloudflared: <https://www.cloudflare.com/disclosure/>

## Supported versions

Only the latest release of the app gets fixes. It tracks the latest Executor
release, so security fixes from upstream reach you through normal app
updates.
