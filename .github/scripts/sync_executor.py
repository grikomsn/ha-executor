"""Move the app to the newest Executor release it can safely take.

Run by .github/workflows/sync-executor.yaml (see RELEASING.md). Standard
library only. It:

  1. lists Executor's GitHub releases newer than the tag in the Dockerfile,
     keeping those whose multi-arch image (amd64 + arm64) is on GHCR. The
     self-host line is in beta, so betas are accepted: they are what upstream
     ships, and a stable release sorts above its own betas;
  2. picks the newest one whose image is actually published;
  3. rewrites the Dockerfile `FROM` (tag and index digest), `version` in
     config.yaml (for a beta, its number times 100: Executor 2.0.0-beta.96
     is app version 2.0.0-beta.9600, leaving room for packaging revisions),
     the version in README.md and DOCS.md, and a new CHANGELOG section,
     which takes over the entries under `## Unreleased` (packaging changes
     the workflow merged from the `next` branch);
  4. decides whether a person has to look first: a major version bump, the
     move between beta and stable, or anything the packaging leans on changed
     upstream (the image's entrypoint, CMD, environment, user, working
     directory, ports, volumes or healthcheck, or the commands in
     apps/hosted/self-host/entrypoint.sh).

Outputs (to $GITHUB_OUTPUT when set): `version`, the Executor release (empty
when already current), `app_version`, and `review` (true/false). The pull
request body goes to --body-file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

UPSTREAM = "UsefulSoftwareCo/executor"
REGISTRY = "usefulsoftwareco/executor-selfhost"
IMAGE = f"ghcr.io/{REGISTRY}"
APP = "executor"
DOCKERFILE = Path(f"{APP}/Dockerfile")
CONFIG = Path(f"{APP}/config.yaml")
CHANGELOG = Path(f"{APP}/CHANGELOG.md")
README = Path("README.md")
DOCS = Path(f"{APP}/DOCS.md")

# Executor tags the self-host line as `executor@2.0.0-beta.79`; older lines
# used `v1.5.34` or the bare version.
VERSION = r"\d+\.\d+\.\d+(?:-beta\.\d+)?"
FROM_RE = re.compile(
    rf"^FROM {re.escape(IMAGE)}:(?P<tag>{VERSION})@(?P<digest>sha256:[0-9a-f]{{64}})$",
    re.M,
)
VERSION_RE = re.compile(r'^version: "[^"]*"$', re.M)
README_TABLE_RE = re.compile(rf"(\| \[Executor\]\(executor/\) \| Executor ){VERSION}( self-host)")
README_RELEASES_RE = re.compile(rf"(Versions follow Executor \(`){VERSION}(`\))")
DOCS_RE = re.compile(rf"(built on \(`){VERSION}(`\))")
RELEASE_TAG_RE = re.compile(rf"^(?:executor@|v)?(?P<version>{VERSION})$")
UNRELEASED_RE = re.compile(r"^## Unreleased[ \t]*\n(?P<entries>.*?)(?=^## |\Z)", re.M | re.S)
VERSION_PARTS_RE = re.compile(r"^(?P<base>\d+\.\d+\.\d+)(?:-beta\.(?P<beta>\d+))?$")

INDEX_TYPES = (
    "application/vnd.oci.image.index.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json"
)
MANIFEST_TYPES = (
    "application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.v2+json"
)
# What run.sh, the Dockerfile, config.yaml and the smoke test depend on in the
# upstream image's configuration (RELEASING.md, "The packaging leans on ...").
CONFIG_KEYS = (
    "Entrypoint",
    "Cmd",
    "Env",
    "User",
    "WorkingDir",
    "ExposedPorts",
    "Volumes",
    "Healthcheck",
)
# run.sh execs this to prepare /app/data and drop to the `executor` user.
ENTRYPOINT = "apps/hosted/self-host/entrypoint.sh"


def key(version: str) -> tuple[int, ...]:
    """Sort key: betas below the stable release of the same version."""
    match = VERSION_PARTS_RE.match(version)
    base = tuple(int(p) for p in match.group("base").split("."))
    beta = match.group("beta")
    return (*base, 1, 0) if beta is None else (*base, 0, int(beta))


def app_version(version: str) -> str:
    """The app version for an Executor release, with room for packaging revisions.

    The Supervisor ignores anything after a beta number when it compares
    versions, so a beta's number is multiplied by 100 and the last two digits
    count packaging revisions (see check_version.py and RELEASING.md).
    """
    match = VERSION_PARTS_RE.match(version)
    beta = match.group("beta")
    return version if beta is None else f"{match.group('base')}-beta.{int(beta) * 100}"


def http(url: str, headers: dict[str, str] | None = None) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "ha-executor-sync", **(headers or {})})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def github(path: str) -> object:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = http(f"https://api.github.com/{path}", headers)
    return json.loads(body)


class Registry:
    def __init__(self) -> None:
        body = http(f"https://ghcr.io/token?scope=repository:{REGISTRY}:pull")
        self.auth = {"Authorization": f"Bearer {json.loads(body)['token']}"}

    def get(self, path: str, accept: str | None = None) -> tuple[dict, str]:
        """The JSON at `path` and the sha256 digest of its exact bytes."""
        headers = dict(self.auth)
        if accept:
            headers["Accept"] = accept
        body = http(f"https://ghcr.io/v2/{REGISTRY}/{path}", headers)
        return json.loads(body), f"sha256:{hashlib.sha256(body).hexdigest()}"

    def index(self, tag: str) -> tuple[str, dict] | None:
        """(digest, index) of a multi-arch tag with amd64 and arm64, else None."""
        try:
            index, digest = self.get(f"manifests/{tag}", INDEX_TYPES)
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return None
            raise
        arches = {m.get("platform", {}).get("architecture") for m in index.get("manifests", [])}
        if not {"amd64", "arm64"} <= arches:
            return None
        return digest, index

    def runtime_config(self, index: dict) -> dict:
        amd64 = next(m for m in index["manifests"] if m["platform"]["architecture"] == "amd64")
        manifest, _ = self.get(f"manifests/{amd64['digest']}", MANIFEST_TYPES)
        blob, _ = self.get(f"blobs/{manifest['config']['digest']}")
        config = blob.get("config", {})
        return {k: config.get(k) for k in CONFIG_KEYS}


def normalize(config: dict, version: str) -> dict:
    """The config with the release's own version masked, so only real changes show.

    The image sets `EXECUTOR_BUILD_VERSION` to its release, so comparing the
    environment verbatim would ask for a review on every single update.
    """

    def scrub(value: object) -> object:
        if isinstance(value, str):
            return value.replace(version, "<version>")
        if isinstance(value, list):
            return [scrub(item) for item in value]
        if isinstance(value, dict):
            return {k: scrub(item) for k, item in value.items()}
        return value

    return scrub(config)


def releases() -> dict[str, dict]:
    """Executor releases by version. Betas included: that is all the 2.0 line has."""
    found: dict[str, dict] = {}
    for page in range(1, 11):
        batch = github(f"repos/{UPSTREAM}/releases?per_page=100&page={page}")
        for release in batch:
            match = RELEASE_TAG_RE.match(release["tag_name"])
            if match and not release["draft"]:
                found[match.group("version")] = release
        if len(batch) < 100:
            break
    return found


def tag_ref(version: str, release: dict | None) -> str:
    """The git ref for a version: its release tag, or `executor@<version>`."""
    return release["tag_name"] if release else f"executor@{version}"


def entrypoint_commands(version: str, release: dict | None) -> list[str] | None:
    """The self-host entrypoint at a release, without comments and blank lines."""
    ref = tag_ref(version, release)
    try:
        body = http(f"https://raw.githubusercontent.com/{UPSTREAM}/{ref}/{ENTRYPOINT}")
    except urllib.error.HTTPError:
        return None
    return [
        line.strip()
        for line in body.decode().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def add_section(changelog: str, version: str, section: str) -> str:
    """The changelog with a section for `version` on top, `## Unreleased` folded in."""
    if re.search(rf"^## {re.escape(version)}\s*$", changelog, re.M):
        return changelog
    unreleased = UNRELEASED_RE.search(changelog)
    if unreleased:
        changelog = changelog[: unreleased.start()] + changelog[unreleased.end() :]
        entries = unreleased.group("entries").strip()
        if entries:
            section = f"{section.rstrip()}\n{entries}\n"
    head, sep, rest = changelog.partition("\n## ")
    if not sep:
        return f"{changelog.rstrip()}\n\n{section}"
    return f"{head.rstrip()}\n\n{section}\n{sep.lstrip()}{rest}"


def write_output(**values: str) -> None:
    for name, value in values.items():
        print(f"{name}={value}")
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as out:
            for name, value in values.items():
                out.write(f"{name}={value}\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--body-file", default="sync-body.md")
    parser.add_argument("--next", default="", help="commit of `next` merged into the working tree")
    args = parser.parse_args()

    dockerfile = DOCKERFILE.read_text()
    current = FROM_RE.search(dockerfile)
    if current is None:
        print(f"::error file={DOCKERFILE}::No pinned `FROM {IMAGE}:<x.y.z[-beta.n]>@sha256:...` line.")
        return 1
    tag = current.group("tag")

    found = releases()
    if tag not in found:
        print(f"::warning::Executor {tag} has no GitHub release; its configuration is compared by tag.")

    # Betas are followed until the stable release of their version; once the
    # app is on a stable release, it takes stable releases only.
    newer = sorted(
        (v for v in found if key(v) > key(tag) and ("-beta." in tag or "-beta." not in v)),
        key=key,
    )
    if not newer:
        print(f"Executor {tag} is the newest release.")
        write_output(version="", app_version="", review="false")
        return 0

    registry = Registry()
    target = digest = target_index = None
    for version in reversed(newer):
        published = registry.index(version)
        if published is None:
            print(f"{version}: no multi-arch image on GHCR yet, skipped.")
            continue
        target, (digest, target_index) = version, published
        break
    if target is None:
        print(f"No release newer than {tag} has an image yet.")
        write_output(version="", app_version="", review="false")
        return 0

    # Does a person have to look before it ships?
    reasons = []
    if int(target.split(".")[0]) != int(tag.split(".")[0]):
        reasons.append(
            f"The major version changed from {tag.split('.')[0]} to {target.split('.')[0]}: "
            "read the release notes for breaking changes."
        )
    if "-beta." in tag and "-beta." not in target:
        reasons.append(
            f"{target} is the first stable release of its line: check that what the "
            "packaging assumes about the beta still holds."
        )
    if "-beta." not in tag and "-beta." in target:
        reasons.append(
            f"{target} is a beta, and the app has been on stable releases: check "
            "whether it should follow a new beta line."
        )
    old_index = registry.index(tag)
    if old_index is None:
        reasons.append(f"The image for {tag} is gone, so its configuration could not be compared.")
    else:
        old_config = normalize(registry.runtime_config(old_index[1]), tag)
        new_config = normalize(registry.runtime_config(target_index), target)
        for name in CONFIG_KEYS:
            if old_config[name] != new_config[name]:
                reasons.append(
                    f"The image's `{name}` changed: `{json.dumps(old_config[name])}` → "
                    f"`{json.dumps(new_config[name])}`."
                )
    old_release, new_release = found.get(tag), found[target]
    old_entry = entrypoint_commands(tag, old_release)
    new_entry = entrypoint_commands(target, new_release)
    if old_entry is None or new_entry is None:
        reasons.append(f"`{ENTRYPOINT}` could not be read at both tags.")
    elif old_entry != new_entry:
        reasons.append(
            f"`{ENTRYPOINT}` changed "
            f"([diff](https://github.com/{UPSTREAM}/compare/{tag_ref(tag, old_release)}...{tag_ref(target, new_release)})): "
            "check whether run.sh has to do the same as root."
        )

    # Rewrite the files.
    version = app_version(target)
    DOCKERFILE.write_text(
        FROM_RE.sub(f"FROM {IMAGE}:{target}@{digest}", dockerfile, count=1)
    )
    CONFIG.write_text(VERSION_RE.sub(f'version: "{version}"', CONFIG.read_text(), count=1))
    readme = README.read_text()
    readme = README_TABLE_RE.sub(rf"\g<1>{target}\g<2>", readme, count=1)
    readme = README_RELEASES_RE.sub(rf"\g<1>{target}\g<2>", readme, count=1)
    README.write_text(readme)
    DOCS.write_text(DOCS_RE.sub(rf"\g<1>{target}\g<2>", DOCS.read_text(), count=1))

    shipped = [v for v in sorted(found, key=key) if key(tag) < key(v) <= key(target)]
    links = ", ".join(
        f"[{v}](https://github.com/{UPSTREAM}/releases/tag/{tag_ref(v, found[v])})"
        for v in shipped
    )
    section = (
        f"## {version}\n\n"
        f"- Based on the official Executor self-host image {target}.\n"
        f"  Release notes: {links}.\n"
    )
    CHANGELOG.write_text(add_section(CHANGELOG.read_text(), version, section))

    body = [
        f"Executor {tag} → **{target}** ({IMAGE}@`{digest}`), app version `{version}`.",
        "",
        "Release notes: " + links,
        "",
    ]
    if args.next:
        # The workflow looks for `next@<commit>` in main's history to tell that
        # the branch has shipped, so keep this form.
        body += [f"Also carries the packaging changes from next@{args.next} (see the CHANGELOG).", ""]
    if reasons:
        body += ["### Needs a look before merging", ""] + [f"- {r}" for r in reasons]
        body += ["", "See RELEASING.md for what the packaging depends on. Merge by hand once checked."]
    else:
        body += [
            "The image's entrypoint, CMD, environment, user, working directory, ports, volumes "
            f"and healthcheck, the commands in `{ENTRYPOINT}`, and the major version are "
            "unchanged, so this merges itself once CI (including the smoke test) passes."
        ]
    run = os.environ.get("GITHUB_RUN_ID")
    if run:
        repo = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}"
        body += ["", f"_Opened by the [Sync Executor]({repo}/actions/runs/{run}) workflow._"]
    Path(args.body_file).write_text("\n".join(body) + "\n")

    write_output(version=target, app_version=version, review="true" if reasons else "false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
