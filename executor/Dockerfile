# Images are pinned by tag and multi-arch index digest; Renovate updates both
# (and `version` in config.yaml with the Executor tag). Any change here needs
# a version bump and a CHANGELOG.md entry: see RELEASING.md.

FROM docker.io/tailscale/tailscale:v1.104.7@sha256:72c1e19e0aedca96b8533bbb0b4368564410ff20b17e53b804eb6c1f04a31be4 AS tailscale
FROM docker.io/cloudflare/cloudflared:2026.11.2@sha256:55c7e3e8d89d5e8d20b75a82f3602cbf98e06db406e73e282073cfdc5a9a3af6 AS cloudflared
FROM ghcr.io/jqlang/jq:1.8.2@sha256:b9c68867e5766576263a222e91db3de422d802069c7af70440e667a95344e486 AS jq
# Static BusyBox for the wrapper scripts: the upstream image has a shell but no
# sed, sleep or date.
FROM docker.io/library/busybox:1.38.0-musl@sha256:80e38f9a1b39188b8bdb28879178edb322a4402b081a9aedda1924609decd6f6 AS busybox

# The setup gate in front of Executor: this repository's own code, compiled on
# the build machine for the target architecture.
FROM --platform=$BUILDPLATFORM docker.io/library/golang:1.27.4-alpine@sha256:70bd7ddea8b6cbe5d6943cde279d6b67feb10cc924fb9100d1d8757c1575b280 AS setup-gate
ARG TARGETARCH
WORKDIR /src
COPY setup-gate/ ./
RUN CGO_ENABLED=0 GOOS=linux GOARCH=$TARGETARCH go build -trimpath -ldflags='-s -w' -o /setup-gate .

# Official Executor self-host image (multi-arch: amd64, arm64), on distroless
# Debian 12. It starts as root and drops to the `executor` user.
FROM ghcr.io/usefulsoftwareco/executor-selfhost:2.0.0-beta.79@sha256:a985a591b8e29997a23b37136bcafa12b36ce3ebee5a012778e7e727864d19eb

COPY --from=tailscale /usr/local/bin/tailscale /usr/local/bin/tailscaled /usr/local/bin/
COPY --from=cloudflared /usr/local/bin/cloudflared /usr/local/bin/
COPY --from=jq /jq /usr/local/bin/jq
COPY --from=setup-gate /setup-gate /usr/local/bin/setup-gate
# BusyBox goes in its own directory, which only the wrapper scripts put on
# their PATH, after the image's own tools.
COPY --from=busybox /bin/busybox /ha/bin/busybox
COPY rootfs/ /
RUN /ha/bin/busybox --install -s /ha/bin && chmod 0755 /ha/*.sh

# Executor listens on loopback only, where nothing but the setup gate (on
# 4400) reaches it. Set here, not only in run.sh: the upstream HEALTHCHECK
# (`executor-host health`) reads PORT from the image environment.
ENV HOST=127.0.0.1 PORT=4401

# Wraps the upstream entrypoint: turns the app options into the environment
# variables Executor reads, starts the setup gate and the optional tunnels,
# then hands over to `executor-entrypoint executor-host serve`.
ENTRYPOINT ["/ha/run.sh"]
