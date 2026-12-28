"""Exercise release gates without contacting GitHub or a registry."""

import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import release_images as images
import release_version as version

REPO = "owner/finance"
SHA = "a" * 40
TAG = "v1.0.0"
DIGESTS = {"api": "sha256:" + "a" * 64, "web": "sha256:" + "b" * 64}
REPOS = {key: f"ghcr.io/{REPO}-{key}" for key in images.COMPONENTS}


class ReleaseTests(unittest.TestCase):
    def test_titles(self):
        self.assertEqual(version.next_tag("feat: first", []), TAG)
        for title, expected in (
            ("feat: report", "v1.11.0"),
            ("fix(web): chart", "v1.10.3"),
            ("feat(api)!: schema", "v2.0.0"),
            ("docs: usage", None),
            ("fix: ", None),
        ):
            with self.subTest(title=title):
                tags = ["v1.9.9", "v1.10.2", "v2.0.0-rc1"]
                self.assertEqual(version.next_tag(title, tags), expected)

    @patch("release_version.run", return_value="fix: commit")
    def test_pr_or_direct_push(self, run):
        pull = {
            "merged_at": "today",
            "merge_commit_sha": SHA,
            "base": {"ref": "main"},
            "title": "feat: PR",
        }
        self.assertEqual(version.release_title([pull], SHA), "feat: PR")
        run.assert_not_called()
        self.assertEqual(version.release_title([], SHA), "fix: commit")

    @patch("release_version.pages")
    @patch("release_version.run")
    def test_resume_existing_tag(self, run, pages):
        pages.return_value = []
        run.side_effect = [SHA, SHA, TAG, json.dumps(DIGESTS)]
        self.assertEqual(version.plan(REPO, SHA), (TAG, DIGESTS))
        pages.return_value = [{"tag_name": TAG, "draft": False}]
        run.side_effect = [SHA, SHA, TAG]
        self.assertIsNone(version.plan(REPO, SHA))
        pages.return_value = []
        run.side_effect = [SHA, SHA, TAG, '{"api":"bad"}']
        with self.assertRaises(RuntimeError):
            version.plan(REPO, SHA)

    @patch("release_version.run", side_effect=["other", SHA])
    def test_old_commit(self, _run):
        with self.assertRaises(RuntimeError):
            version.plan(REPO, SHA)

    @patch("release_images.manifest")
    def test_incomplete_architectures(self, manifest):
        entry = {
            "platform": {"os": "linux", "architecture": "amd64"},
            "digest": DIGESTS["api"],
        }
        manifest.return_value = {"manifests": [entry, entry]}
        with self.assertRaises(RuntimeError):
            images.platforms("ref")

    @patch("release_images.run")
    def test_wrong_revision(self, run):
        run.return_value = json.dumps(
            [{"Os": "linux", "Architecture": "arm64", "Config": {"Labels": {}}}]
        )
        with self.assertRaises(RuntimeError):
            images.check_image("ref", "arm64", SHA)

    @patch("release_images.check_image")
    @patch("release_images.platforms", return_value={"amd64": DIGESTS["api"]})
    @patch("release_images.run")
    @patch("release_images.resolve")
    def test_refuse_conflict_and_resume(self, resolve, run, _platforms, _check):
        resolve.side_effect = [None, DIGESTS["api"]]
        with self.assertRaises(RuntimeError):
            images.promote(REPOS, TAG, DIGESTS, SHA)
        self.assertFalse(any("create" in call.args for call in run.call_args_list))
        resolve.side_effect = [DIGESTS["api"], None, *DIGESTS.values()]
        images.promote(REPOS, TAG, DIGESTS, SHA)
        writes = [c.args for c in run.call_args_list if "create" in c.args]
        self.assertEqual(len(writes), 1)
        self.assertIn(f"{REPOS['web']}:{TAG}", writes[0])

    @patch("release_images.subprocess.check_output")
    def test_auth_failure_is_not_missing_image(self, output):
        output.side_effect = subprocess.CalledProcessError(1, "docker", "denied")
        with self.assertRaises(RuntimeError):
            images.resolve("ref")

    def test_archive_config_bytes(self):
        configs = {"api": b'{ "id": 1 }\n', "web": b'{"id":2}'}
        entries = [
            {"Config": key, "RepoTags": [f"finance-ci-{key}:amd64"]} for key in configs
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "images-amd64.tar"
            with tarfile.open(path, "w") as bundle:
                files = {**configs, "manifest.json": json.dumps(entries).encode()}
                for name, data in files.items():
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    bundle.addfile(info, io.BytesIO(data))
            actual = images.config_digests(path, "amd64")
            for key, data in configs.items():
                self.assertEqual(
                    actual[f"finance-ci-{key}:amd64"],
                    "sha256:" + hashlib.sha256(data).hexdigest(),
                )
            with self.assertRaisesRegex(ValueError, "Missing images"):
                images.config_digests(path, "arm64")

    @patch("release_images.manifest")
    @patch("release_images.run")
    def test_manifest_and_config_are_distinct(self, run, manifest):
        run.return_value = f"tag: digest: {DIGESTS['web']} size: 512"
        manifest.return_value = {"config": {"digest": DIGESTS["api"]}}
        args = (REPOS["api"], "local", "amd64", "1-1", DIGESTS["api"])
        self.assertEqual(images.push_child(*args), DIGESTS["web"])
        manifest.return_value = {"config": {"digest": DIGESTS["web"]}}
        with self.assertRaisesRegex(RuntimeError, "Published config"):
            images.push_child(*args)

    @patch(
        "release_images.config_digests",
        new=lambda path, arch: {
            f"finance-ci-{key}:{arch}": digest for key, digest in DIGESTS.items()
        },
    )
    @patch("release_images.check_image", new=lambda *args: None)
    @patch("release_images.run")
    @patch("release_images.push_child")
    @patch("release_images.resolve")
    @patch("release_images.platforms")
    def test_indexes_from_archives(self, platforms, resolve, push, run):
        children = dict(zip(images.ARCHES, DIGESTS.values(), strict=True))
        platforms.return_value = children
        push.side_effect = lambda _repo, _tag, arch, *_: children[arch]
        resolve.side_effect = list(DIGESTS.values())
        pair = images.create_indexes(REPOS, SHA, "1-1", Path("."))
        self.assertEqual(pair, DIGESTS)
        self.assertEqual(push.call_count, 4)
        loads = [c.args[-1] for c in run.call_args_list if "load" in c.args]
        self.assertEqual(loads, ["images-amd64.tar", "images-arm64.tar"])
        platforms.return_value = {**children, "arm64": DIGESTS["api"]}
        resolve.side_effect = [DIGESTS["api"]]
        with self.assertRaisesRegex(RuntimeError, "Index differs"):
            images.create_indexes(REPOS, SHA, "1-2", Path("."))

    @patch("release_version.plan", return_value=(TAG, DIGESTS))
    @patch("release_version.promote")
    @patch("release_version.run")
    def test_no_release_on_partial_failure(self, run, promote, _plan):
        promote.side_effect = RuntimeError("second image failed")
        with self.assertRaises(RuntimeError):
            version.publish(REPO, SHA, Path("."))
        run.assert_not_called()
        promote.side_effect = None
        run.side_effect = RuntimeError("compose failed")
        with patch.dict(os.environ), self.assertRaises(RuntimeError):
            version.publish(REPO, SHA, Path("."))
        run.assert_called_once_with("bash", "tests/check_release.sh")

    @patch.dict(os.environ, GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1")
    @patch("release_version.plan", return_value=(TAG, None))
    @patch("release_version.create_indexes", return_value=DIGESTS)
    @patch("release_version.reserve")
    @patch("release_version.promote")
    @patch("release_version.run")
    def test_release_pair(self, run, promote, reserve, create, _plan):
        run.side_effect = ["", SHA, SHA, ""]
        with patch("builtins.print"):
            version.publish(REPO, SHA, Path("."))
        create.assert_called_once_with(REPOS, SHA, "123-1", Path("."))
        reserve.assert_called_once_with(TAG, SHA, DIGESTS)
        promote.assert_called_once_with(REPOS, TAG, DIGESTS, SHA)
        args = run.call_args.args
        self.assertEqual(args[:4], ("gh", "release", "create", TAG))
        for digest in DIGESTS.values():
            self.assertIn(digest, args[-1])
