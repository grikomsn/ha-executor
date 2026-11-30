# Releasing

Home Assistant decides everything from `version` in
[`executor/config.yaml`](executor/config.yaml): the version users see, the
image tag the Supervisor pulls, and whether an update is offered.

## Version scheme

```text
<Executor tag>[.<revision>]
2.0.0-beta.79   Executor 2.0.0-beta.79
2.0.0-beta.80   next Executor beta, which also carries any packaging changes
2.0.0           Executor 2.0.0
2.0.0.1         same Executor, first packaging change (scripts, setup gate, Tailscale, cloudflared, jq, BusyBox, options)
2.0.1           next Executor release (revision resets)
```

Home Assistant only offers an update when the new version sorts higher. The
Supervisor compares versions with
[AwesomeVersion](https://github.com/ludeeus/awesomeversion), which orders a
beta only by its number: `2.0.0-beta.79.1`, `2.0.0-beta.79-1` and every other
suffix sort the same as `2.0.0-beta.79` (checked with awesomeversion 25.8.0,
the version the Supervisor pins). So **while Executor is in beta, a packaging
change can't be released on its own**: it goes out with the next Executor
beta, which upstream ships often. Once Executor is stable, the four-part form
works as in the other apps.

Don't use a suffix like `2.0.0-1` for stable versions either: AwesomeVersion
reads `-1` as a pre-release, so it sorts *below* `2.0.0`.

## What CI enforces

`Version and changelog` in [CI](.github/workflows/ci.yaml) runs
[`check_version.py`](.github/scripts/check_version.py) on every pull request:

- `version` is the Executor tag from the Dockerfile; for a stable tag,
  optionally plus `.<revision>`.
- `executor/CHANGELOG.md` has a `## <version>` section.
- If the Dockerfile instructions, `rootfs/`, `setup-gate/`, or the options in
  `config.yaml` changed, `version` must be higher than on `main`. The error
  message names the version to use, or, on a beta, says to move to the next
  Executor beta. Edits to comments, docs, translations and the `image` key
  don't need a bump.

`lint` runs ShellCheck, yamllint, and `gofmt`, `go vet` and the tests of
[`setup-gate`](executor/setup-gate/).

The amd64 build also runs [`smoke_test.sh`](.github/scripts/smoke_test.sh),
which starts the image and checks that:

- Executor answers through the gate, the image's `HEALTHCHECK` passes, and
  Executor listens on loopback only and runs as the `executor` user;
- before setup, everything but `/health` is gated, a wrong code is refused,
  and the code from the log gets a cookie that lets requests through;
- first-run setup works through the gate, after which the gate forwards
  everything, also after a restart, without printing a new code.

To run it yourself: `docker build -t ha-executor:dev executor` and then
`.github/scripts/smoke_test.sh ha-executor:dev`.

## Dependency updates (Renovate)

[Renovate](renovate.json) opens PRs on Monday mornings (UTC):

| PR | What it changes | What you do |
| --- | --- | --- |
| **GitHub Actions** | Action versions and commit SHAs | Nothing. It merges itself when CI passes. |
| **Executor** | Dockerfile tag and digest, and `version` in `config.yaml` | Read the [release notes](https://github.com/UsefulSoftwareCo/executor/releases), add a `## <new version>` CHANGELOG section, then merge. |
| **Tailscale, cloudflared, jq and BusyBox** | Dockerfile tag and digest, including the Go image that builds `setup-gate` | Bump `version` (CI names it) and add a CHANGELOG section. While Executor is in beta, merge it into the next Executor PR instead. |

Renovate follows Executor betas until the stable release of the same
version, then stable releases only.

The packaging leans on a few things in Executor that a release could change,
so look for them in its release notes:

- **`GET /api/auth/self-host/config`** answers `"setup": true` until the
  first account exists. The setup gate opens when it says `false`. The smoke
  test fails if this changes.
- **The data folder.** Executor keeps everything in `EXECUTOR_DATA_DIR`
  (`/app/data`), and its entrypoint hands that folder to the `executor` user.
- **`HOST`, `PORT` and the `HEALTHCHECK`.** Executor listens on `HOST:PORT`,
  and `executor-host health` probes `127.0.0.1:$PORT`.
- **`EXECUTOR_TRUSTED_PROXIES`** and how Executor reads `X-Forwarded-For`.

## Publishing

Merging to `main` runs the [Release workflow](.github/workflows/release.yaml)
when `version` has no `v<version>` tag yet. It:

1. Builds `amd64` and `aarch64` images natively with Home Assistant's
   [builder actions](https://github.com/home-assistant/builder) and pushes
   `ghcr.io/grikomsn/{amd64,aarch64}-ha-executor:<version>`.
2. Publishes the multi-arch image `ghcr.io/grikomsn/ha-executor:<version>`
   (and `latest`). Every image is signed with Cosign (keyless, GitHub OIDC).
3. Creates the `v<version>` tag and a GitHub release with the CHANGELOG
   section, marked as a pre-release for Executor betas.

Tags are never overwritten: if a version is already published, the build is
skipped.

The Supervisor downloads images anonymously, so the
`ghcr.io/grikomsn/ha-executor` package must be public (GitHub → package
settings → Change visibility), and so must this repository for Home Assistant
to add it.

Because `image:` is set in `config.yaml`, there is a window of a few minutes
between the merge and the end of the build where a Supervisor may already
offer the update but can't download it yet. Merge only when CI is green, so
that the release build doesn't fail.

To check a published image's signature (needs Cosign 3 or later; the builder
signs with Cosign 3, and Cosign 2 reports "no signatures found"):

```sh
cosign verify ghcr.io/grikomsn/ha-executor:<version> \
  --certificate-identity-regexp '^https://github\.com/grikomsn/ha-executor/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```
