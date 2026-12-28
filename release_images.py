"""Publish the two tested Docker archives as a verified pair of GHCR indexes."""

import hashlib
import json
import re
import subprocess
import tarfile

ARCHES = ("amd64", "arm64")
COMPONENTS = ("api", "web")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
TOOLS = ("docker", "buildx", "imagetools")


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def checked_digest(value):
    if not DIGEST.fullmatch(value):
        raise ValueError(f"Invalid image digest: {value}")
    return value


def resolve(reference):
    """Treat only an explicitly missing manifest as available for publication."""
    try:
        output = subprocess.check_output(
            [*TOOLS, "inspect", reference], text=True, stderr=subprocess.STDOUT
        )
    except subprocess.CalledProcessError as error:
        if re.search(
            r"manifest unknown|manifest_unknown|: not found\s*$", error.output, re.I
        ):
            return None
        raise RuntimeError(error.output) from error
    match = re.search(r"^Digest:\s+(\S+)", output, re.M)
    if not match:
        raise RuntimeError(f"Missing digest for {reference}")
    return checked_digest(match[1])


def manifest(reference):
    return json.loads(run(*TOOLS, "inspect", "--raw", reference))


def check_image(reference, arch, sha):
    info = json.loads(run("docker", "image", "inspect", reference))[0]
    labels = info["Config"].get("Labels") or {}
    if (info["Os"], info["Architecture"]) != ("linux", arch):
        raise RuntimeError(f"Unexpected platform for {reference}")
    if labels.get("org.opencontainers.image.revision") != sha:
        raise RuntimeError(f"Unexpected revision for {reference}")


def config_digests(archive, arch):
    """Hash the exact config blobs exported by docker save, not local image IDs."""
    tags = {f"finance-ci-{key}:{arch}" for key in COMPONENTS}
    result = {}
    with tarfile.open(archive, "r:") as bundle:
        entries = json.load(bundle.extractfile("manifest.json"))
        for entry in entries:
            for tag in tags.intersection(entry.get("RepoTags") or []):
                if tag in result:
                    raise ValueError(f"Duplicate image in archive: {tag}")
                member = bundle.getmember(entry["Config"])
                if not member.isfile():
                    raise ValueError(f"Invalid image config for {tag}")
                data = bundle.extractfile(member).read()
                result[tag] = "sha256:" + hashlib.sha256(data).hexdigest()
    if result.keys() != tags:
        raise ValueError(f"Missing images in archive: {sorted(tags - result.keys())}")
    return result


def push_child(repo, local, arch, attempt, expected):
    target = f"{repo}:ci-{attempt}-{arch}"
    run("docker", "tag", local, target)
    output = run("docker", "push", "--platform", f"linux/{arch}", target)
    match = re.search(r"digest:\s+(sha256:[0-9a-f]{64})", output)
    if not match:
        raise RuntimeError(f"Missing push digest for {target}")
    child = match[1]
    actual = checked_digest(manifest(f"{repo}@{child}")["config"]["digest"])
    if actual != expected:
        raise RuntimeError(
            f"Published config differs for {local}: expected {expected}, got {actual}"
        )
    print(f"Verified {local} config {actual}")
    return child


def create_indexes(repos, sha, attempt, directory):
    children = {key: {} for key in COMPONENTS}
    for arch in ARCHES:
        archive = directory / f"images-{arch}.tar"
        configs = config_digests(archive, arch)
        run("docker", "load", "-i", str(archive))
        for key, repo in repos.items():
            local = f"finance-ci-{key}:{arch}"
            check_image(local, arch, sha)
            children[key][arch] = push_child(repo, local, arch, attempt, configs[local])
    result = {}
    for key, repo in repos.items():
        candidate = f"{repo}:ci-{attempt}"
        sources = [f"{repo}@{child}" for child in children[key].values()]
        run(*TOOLS, "create", "--tag", candidate, *sources)
        result[key] = checked_digest(resolve(candidate) or "")
        if platforms(f"{repo}@{result[key]}") != children[key]:
            raise RuntimeError("Index differs from the tested manifests")
    return result


def platforms(reference):
    entries = manifest(reference)["manifests"]
    result = {
        item["platform"]["architecture"]: checked_digest(item["digest"])
        for item in entries
        if item["platform"]["os"] == "linux"
    }
    if len(entries) != len(ARCHES) or set(result) != set(ARCHES):
        raise RuntimeError(f"Expected Linux AMD64 and ARM64 in {reference}")
    return result


def promote(repos, tag, digests, sha):
    """Check both targets before writing either version tag."""
    pending = {}
    for key, repo in repos.items():
        pinned = f"{repo}@{checked_digest(digests[key])}"
        for arch, digest in platforms(pinned).items():
            child = f"{repo}@{digest}"
            run("docker", "pull", "--platform", f"linux/{arch}", child)
            check_image(child, arch, sha)
        target = f"{repo}:{tag}"
        current = resolve(target)
        if current is None:
            pending[target] = pinned
        elif current != digests[key]:
            raise RuntimeError(f"Refusing to overwrite {target}")
    for target, pinned in pending.items():
        run(*TOOLS, "create", "--tag", target, pinned)
    for key, repo in repos.items():
        if resolve(f"{repo}:{tag}") != digests[key]:
            raise RuntimeError(f"Version verification failed for {repo}")
