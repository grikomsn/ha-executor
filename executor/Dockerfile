# Images are pinned by tag and multi-arch index digest; Renovate updates both
# (and `version` in config.yaml with the Executor tag). Any change here needs
# a version bump and a CHANGELOG.md entry: see RELEASING.md.

FROM docker.io/tailscale/tailscale:v1.106.6@sha256:b6f00ab1c0a8423591e587847c58ac21f64c043fc644a161a7f85791dbd94f45 AS tailscale
FROM docker.io/cloudflare/cloudflared:2026.12.2@sha256:1984c699f48667554b8249e4f4953bf3d217ec20a9f6974a3770fb79712087e4 AS cloudflared
FROM ghcr.io/jqlang/jq:1.8.2@sha256:b9c68867e5766576263a222e91db3de422d802069c7af70440e667a95344e486 AS jq
# Static BusyBox for the wrapper scripts: the upstream image has a shell but no
# sed, sleep or date.
FROM docker.io/library/busybox:1.38.0-musl@sha256:d08c8fa1bd2ff48a2e28bab531d5076edf66eed42730a526557206210ebe529c AS busybox

# The setup gate in front of Executor: this repository's own code, compiled on
# the build machine for the target architecture.
FROM --platform=$BUILDPLATFORM docker.io/library/golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS setup-gate
ARG TARGETARCH
WORKDIR /src
COPY setup-gate/ ./
RUN CGO_ENABLED=0 GOOS=linux GOARCH=$TARGETARCH go build -trimpath -ldflags='-s -w' -o /setup-gate .

# Official Executor self-host image (multi-arch: amd64, arm64), on distroless
# Debian 12. It starts as root and drops to the `executor` user.
FROM ghcr.io/usefulsoftwareco/executor-selfhost:2.0.0-beta.108@sha256:afebce3f5262633b51374912c01fd3d1edfbfae9e95e850f96d8f9768b456274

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
