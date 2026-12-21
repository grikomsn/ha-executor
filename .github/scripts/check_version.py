"""Check the app version before it can reach users.

Rules (see RELEASING.md):
  1. `version` in config.yaml follows the Executor tag in the Dockerfile. A
     stable tag may be followed by a packaging revision (2.0.0 or 2.0.0.2).
     The Supervisor's version comparison ignores anything after a beta
     number, so a beta's number is multiplied by 100 and the last two digits
     are the packaging revision: Executor 2.0.0-beta.95 is 2.0.0-beta.9500,
     with packaging revisions 2.0.0-beta.9501 and so on. Versions from before
     this scheme equal the tag (2.0.0-beta.95).
  2. CHANGELOG.md has a `## <version>` heading.
  3. With --base <git ref> (pull requests): if anything that ends up in the
     installed app changed (Dockerfile instructions, rootfs/, setup-gate/, or
     config.yaml other than `version` and `image`), `version` must be newer
     than on the base, as Home Assistant's Supervisor compares it
     (AwesomeVersion). A version may never go down.

Exit code 1 with GitHub Actions error annotations when a rule is broken.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

import yaml
from awesomeversion import AwesomeVersion

APP = "executor"
CONFIG = f"{APP}/config.yaml"
DOCKERFILE = f"{APP}/Dockerfile"
CHANGELOG = f"{APP}/CHANGELOG.md"
UPSTREAM_RE = re.compile(
    r"^FROM\s+ghcr\.io/usefulsoftwareco/executor-selfhost:"
    r"(?P<tag>\d+\.\d+\.\d+(?:-beta\.\d+)?)(?:@|\s|$)",
    re.M,
)
# Everything in these folders is built into the image.
APP_PATHS = [f"{APP}/rootfs", f"{APP}/setup-gate"]
IGNORED_CONFIG_KEYS = {"version", "image"}

errors: list[str] = []


def error(file: str, message: str) -> None:
    errors.append(message)
    print(f"::error file={file}::{message}")


def git_show(ref: str, path: str) -> str | None:
    result = subprocess.run(
        ["git", "show", f"{ref}:{path}"], capture_output=True, text=True, check=False
    )
    return result.stdout if result.returncode == 0 else None


def upstream_tag(dockerfile: str) -> str | None:
    match = UPSTREAM_RE.search(dockerfile)
    return match.group("tag") if match else None


def is_beta(tag: str) -> bool:
    return "-beta." in tag


BETA_RE = re.compile(r"^(?P<base>\d+\.\d+\.\d+)-beta\.(?P<number>\d+)$")


def beta_revision(version: str, tag: str) -> int | None:
    """The packaging revision of `version` for Executor beta `tag`.

    x.y.z-beta.<N*100 + r> is revision r of Executor x.y.z-beta.N, and the
    older form x.y.z-beta.N (the tag itself) counts as -1. None when `version`
    doesn't belong to `tag`.
    """
    t, v = BETA_RE.match(tag), BETA_RE.match(version)
    if not t or not v or t["base"] != v["base"]:
        return None
    n, m = int(t["number"]), int(v["number"])
    if m == n:
        return -1
    if n * 100 <= m < n * 100 + 100:
        return m - n * 100
    return None


def app_version(tag: str, revision: int = 0) -> str:
    """The app version for revision `revision` of Executor `tag`."""
    beta = BETA_RE.match(tag)
    if beta:
        return f"{beta['base']}-beta.{int(beta['number']) * 100 + revision}"
    return f"{tag}.{revision}" if revision else tag


def instructions(dockerfile: str) -> list[str]:
    """Dockerfile lines that affect the image (comments and blank lines dropped)."""
    return [
        line.strip()
        for line in dockerfile.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def next_version(base_version: str, base_tag: str | None, tag: str) -> str | None:
    """The version to use for a change, or None when this beta has no revisions left."""
    if tag != base_tag:
        return app_version(tag)
    if is_beta(tag):
        revision = beta_revision(base_version, tag)
        revision = 0 if revision is None else max(revision, 0)
        return app_version(tag, revision + 1) if revision < 99 else None
    parts = base_version.split(".")
    if len(parts) == 4 and parts[3].isdigit():
        return ".".join(parts[:3] + [str(int(parts[3]) + 1)])
    return f"{base_version}.1"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", help="git ref to compare against (pull requests)")
    args = parser.parse_args()

    config = yaml.safe_load(Path(CONFIG).read_text())
    version = str(config["version"])
    tag = upstream_tag(Path(DOCKERFILE).read_text())
    if tag is None:
        error(
            DOCKERFILE,
            "No `FROM ghcr.io/usefulsoftwareco/executor-selfhost:<x.y.z[-beta.n]>` line found.",
        )
        return 1

    # 1. version = Executor tag [+ .revision for stable tags; x100 + revision for betas]
    if is_beta(tag):
        if beta_revision(version, tag) is None:
            error(
                CONFIG,
                f"version {version!r} doesn't match the Executor tag {tag!r}: use "
                f"{app_version(tag)}, or {app_version(tag, 1)} and up for packaging "
                "changes (see RELEASING.md).",
            )
    elif not re.fullmatch(re.escape(tag) + r"(\.[1-9][0-9]*)?", version):
        error(
            CONFIG,
            f"version {version!r} must be the Executor tag {tag!r}, "
            f"optionally with a revision like {tag}.1.",
        )

    # 2. changelog entry
    if not re.search(rf"^## {re.escape(version)}\s*$", Path(CHANGELOG).read_text(), re.M):
        error(CHANGELOG, f"Add a `## {version}` section describing this release.")

    # 3. version bump when the app changed
    if args.base:
        base_config_text = git_show(args.base, CONFIG)
        base_dockerfile = git_show(args.base, DOCKERFILE)
        if base_config_text and base_dockerfile:
            base_config = yaml.safe_load(base_config_text)
            base_version = str(base_config["version"])
            base_tag = upstream_tag(base_dockerfile)

            changed = subprocess.run(
                ["git", "diff", "--name-only", args.base, "HEAD", "--", *APP_PATHS],
                capture_output=True, text=True, check=True,
            ).stdout.split()
            if instructions(base_dockerfile) != instructions(Path(DOCKERFILE).read_text()):
                changed.append(DOCKERFILE)
            strip = lambda c: {k: v for k, v in c.items() if k not in IGNORED_CONFIG_KEYS}
            if strip(config) != strip(base_config):
                changed.append(f"{CONFIG} (options other than version/image)")

            new, old = AwesomeVersion(version), AwesomeVersion(base_version)
            if changed and not new > old:
                suggestion = next_version(base_version, base_tag, tag)
                if suggestion is None:
                    error(
                        CONFIG,
                        f"The app changed ({', '.join(changed)}) but version is still "
                        f"{version}. Home Assistant only offers an update when the "
                        f"version goes up, and Executor {tag} has used all 99 packaging "
                        "revisions. Put this change on the `next` branch instead, "
                        "described under `## Unreleased` in the CHANGELOG: the Sync "
                        "Executor workflow ships it with the next Executor beta. See "
                        "RELEASING.md.",
                    )
                else:
                    error(
                        CONFIG,
                        f"The app changed ({', '.join(changed)}) but version is still "
                        f"{version}. Home Assistant only offers an update when the "
                        f"version goes up: set it to {suggestion} and add a "
                        f"`## {suggestion}` CHANGELOG entry.",
                    )
            elif new < old:
                error(CONFIG, f"version went down from {base_version} to {version}.")
            print(f"base {base_version} -> head {version}; app changed: {bool(changed)}")

    print(f"version {version}, Executor {tag}: {'FAIL' if errors else 'OK'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
