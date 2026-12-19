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
beta only by its number: `2.0.0-beta.79.1`, `2.0.0-beta.79-1` and other
suffixes don't sort above `2.0.0-beta.79`, and with those two `2.0.0-beta.80`
no longer sorts above them, so the next beta wouldn't be offered either
(checked with awesomeversion 25.8.0, the version the Supervisor pins).
`2.0.0-beta.79+1` isn't a valid image tag. So **while Executor is in beta, a
packaging change can't be released on its own**: it goes out with the next
Executor beta, which upstream ships often (see
[Packaging changes during the beta](#packaging-changes-during-the-beta)). Once
Executor is stable, the four-part form works as in the other apps.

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

## Executor updates (Sync Executor)

The [Sync Executor workflow](.github/workflows/sync-executor.yaml) runs every
two hours (or from the Actions tab) and keeps one pull request, `Executor
<version>`, on the `sync/executor` branch. Its
[script](.github/scripts/sync_executor.py):

1. Takes the newest Executor release whose multi-arch image (amd64 + arm64)
   is on GHCR. Executor's 2.0 line is in beta, so betas are followed; a
   stable release sorts above its own betas and is taken when it appears.
   Once the app is on a stable release, it takes stable releases only.
2. Updates the Dockerfile `FROM` (tag and index digest), `version` in
   `config.yaml`, the version in `README.md` and `DOCS.md`, and adds a
   CHANGELOG section linking each Executor release it covers.
3. Turns on auto-merge, so it merges once CI and the smoke test pass and the
   Release workflow publishes it. It labels the PR **needs-review** and
   leaves it for you instead when the major version changed, a beta became
   the stable release of its line, or the upstream image's entrypoint, CMD,
   environment, user, working directory, ports, volumes or healthcheck
   changed, or the commands in `apps/hosted/self-host/entrypoint.sh` changed.
   The PR says which. Check those against `run.sh`, `setup-gate` and the
   Dockerfile (see below), then merge.

If a newer release comes out while the PR is open, the next run moves the
same PR forward. Executor ships often, so one PR may carry several betas;
the Supervisor only cares that the version goes up.

It needs the `EXECUTOR_SYNC_TOKEN` secret: a fine-grained token for this
repository with Contents and Pull requests set to read and write. A pull
request or merge made with the workflow's own `GITHUB_TOKEN` would start
neither CI nor the Release workflow. When the token expires, the workflow
fails at checkout; create a new one and replace the secret. Auto-merge waits
for the checks that the `main` ruleset requires (`lint`, `Version and
changelog` and both `build` jobs).

### Packaging changes during the beta

Sync PRs open and merge on their own, so a packaging change waits on the
`next` branch, and the sync puts it into its next PR:

1. Create `next` from `main` (or add to it if it exists), and describe the
   change under `## Unreleased` at the top of `executor/CHANGELOG.md`. Leave
   `version` and the Executor tag alone.
2. Push it and test it: `gh workflow run ci.yaml --ref next`. **Pushing to
   `next` approves the change**: it ships with the next Executor beta without
   another review.
3. The sync merges `next` into its PR, moves the `## Unreleased` entries into
   the new version's section, and names the commit (`next@<sha>`) in the PR
   body. An open PR is updated when `next` moves.
4. Once `main`'s history names the tip of `next`, the sync deletes the branch.

If `next` stops merging cleanly into `main`, the workflow fails until you
rebase it, so that a beta doesn't quietly ship without it.

## Other dependency updates (Renovate)

[Renovate](renovate.json) opens PRs on Monday mornings (UTC):

| PR | What it changes | What you do |
| --- | --- | --- |
| **GitHub Actions** | Action versions and commit SHAs | Nothing. It merges itself when CI passes. |
| **Tailscale, cloudflared, jq and BusyBox** | Dockerfile tag and digest, including the Go image that builds `setup-gate` | Bump `version` (CI names it) and add a CHANGELOG section. While Executor is in beta, put the update on [`next`](#packaging-changes-during-the-beta) instead. |

Renovate no longer updates Executor; the sync workflow above does.

The packaging leans on a few things in Executor that a release could change.
The sync PR checks most of them; for a **needs-review** PR, look for them in
its release notes (and in `apps/hosted/self-host/entrypoint.sh` and the
`Dockerfile` upstream):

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
