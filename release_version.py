"""Reserve a Finance release and publish it only after both images are ready."""

import json
import os
import re
import sys
from pathlib import Path

from release_images import COMPONENTS, checked_digest, create_indexes, promote, run

VERSION = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def next_tag(title, tags):
    match = re.fullmatch(r"(feat|fix)(?:\([\w./-]+\))?(!?):\s+\S.*", title.strip())
    if not match:
        return None
    versions = [
        tuple(map(int, m.groups())) for tag in tags if (m := VERSION.fullmatch(tag))
    ]
    if not versions:
        return "v1.0.0"
    major, minor, patch = max(versions)
    if match[2]:
        return f"v{major + 1}.0.0"
    if match[1] == "feat":
        return f"v{major}.{minor + 1}.0"
    return f"v{major}.{minor}.{patch + 1}"


def pages(path):
    data = json.loads(run("gh", "api", "--paginate", "--slurp", path))
    return [item for page in data for item in page]


def release_title(pulls, sha):
    titles = [
        pr["title"]
        for pr in pulls
        if pr["merged_at"]
        and pr["merge_commit_sha"] == sha
        and pr["base"]["ref"] == "main"
    ]
    if len(titles) > 1:
        raise RuntimeError("Multiple merged PRs for this commit")
    return titles[0] if titles else run("git", "log", "-1", "--format=%s", sha)


def require_current(sha):
    head = run("git", "ls-remote", "--exit-code", "origin", "refs/heads/main")
    if run("git", "rev-parse", "HEAD") != sha or head.split()[0] != sha:
        raise RuntimeError("The tested commit is no longer the tip of main")


def plan(repo, sha):
    require_current(sha)
    existing = [
        tag
        for tag in run("git", "tag", "--points-at", sha).splitlines()
        if VERSION.fullmatch(tag)
    ]
    if len(existing) > 1:
        raise RuntimeError("Multiple versions reserved on this commit")
    if existing:
        tag = existing[0]
        releases = pages(f"repos/{repo}/releases")
        if any(r["tag_name"] == tag and not r["draft"] for r in releases):
            return None
        raw = run("git", "tag", "-l", tag, "--format=%(contents:subject)")
        digests = json.loads(raw)
        if set(digests) != set(COMPONENTS):
            raise RuntimeError("Incomplete release reservation")
        return tag, {k: checked_digest(v) for k, v in digests.items()}
    title = release_title(pages(f"repos/{repo}/commits/{sha}/pulls"), sha)
    tag = next_tag(title, run("git", "tag", "--list").splitlines())
    return (tag, None) if tag else None


def reserve(tag, sha, digests):
    require_current(sha)
    run(
        "git",
        "-c",
        "user.name=github-actions[bot]",
        "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "tag",
        "-a",
        tag,
        sha,
        "-m",
        json.dumps(digests, sort_keys=True),
    )
    run("git", "push", "origin", f"refs/tags/{tag}")


def publish(repo, sha, directory):
    result = plan(repo, sha)
    if not result:
        print("No new release for this commit")
        return
    tag, digests = result
    repos = {key: f"ghcr.io/{repo.lower()}-{key}" for key in COMPONENTS}
    if not digests:
        attempt = f"{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
        digests = create_indexes(repos, sha, attempt, directory)
        reserve(tag, sha, digests)
    promote(repos, tag, digests, sha)
    os.environ["FINANCE_IMAGE_TAG"] = tag
    run("bash", "tests/check_release.sh")
    require_current(sha)
    notes = [f"Commit `{sha}`", ""]
    notes.extend(
        f"- `{image}:{tag}` — `{digests[key]}`" for key, image in repos.items()
    )
    notes.extend(
        [
            "",
            "Antes da primeira implantação, restaure os dados em /data "
            "com UID/GID 10001 e retire FINANCE_DB_PATH=/app/finance.db. "
            "A atualização das imagens não migra os dados. Consulte docs/PROJECT.md.",
        ]
    )
    run(
        "gh",
        "release",
        "create",
        tag,
        "--repo",
        repo,
        "--verify-tag",
        "--generate-notes",
        "--title",
        tag,
        "--notes",
        "\n".join(notes),
    )
    print(f"Published {tag}")


if __name__ == "__main__":
    publish(
        os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"], Path(sys.argv[1])
    )
