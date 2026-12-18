"""start-executor.sh against stubbed metadata, gcloud, sudo and python3. No VM, no network.

The cases that matter are the refusals: a bundle whose digest does not match, and metadata that
tries to put something unexpected on a command line. Each must end with no executor started and the
script exiting 0, because a failing lifecycle command fails the whole app.
"""
import getpass
import hashlib
import io
import os
import subprocess
import tarfile
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

FEATURE = Path(__file__).resolve().parents[2] / "features/src/workspace-executor"
SCRIPT = FEATURE / "start-executor.sh"
BUNDLE = "_code/workspace_executor-0123456789abcdef.tar.gz"


def make_bundle():
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, text in {"__init__.py": "", "run_executor.py": "print('up')\n"}.items():
            data = text.encode()
            info = tarfile.TarInfo(f"workspace_executor/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return raw.getvalue()


def stub(path, body):
    path.write_text("#!/bin/bash\n" + textwrap.dedent(body))
    path.chmod(0o755)


class StartExecutorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bin, self.meta, self.gcs, self.home = (self.tmp / d for d in ("bin", "meta", "gcs", "home"))
        for d in (self.bin, self.meta, self.gcs / "_code", self.home):
            d.mkdir(parents=True)
        self.launched = self.tmp / "launched"
        stub(self.bin / "curl", f"""
            key="${{@: -1}}"; key="${{key##*/}}"
            [[ -f "{self.meta}/$key" ]] && cat "{self.meta}/$key" || exit 22
            """)
        # gcloud storage cp --quiet gs://bucket/object dest
        stub(self.bin / "gcloud", f"""
            src="$4"; obj="${{src#gs://*/}}"; cp "{self.gcs}/$obj" "$5"
            """)
        stub(self.bin / "sudo", """
            while [[ "$1" == -* ]]; do [[ "$1" == -u ]] && shift; shift; done; exec "$@"
            """)
        stub(self.bin / "setsid", 'exec "$@"\n')
        stub(self.bin / "python3", f"""
            if [[ "$1" == -m ]]; then
              echo "$* | $MAILBOX_BUCKET | $WORKSPACE_ID | $APP_RESOURCE_ID | $PWD" > "{self.launched}"
              exit 0
            fi
            exit 0  # the google-cloud-storage import check
            """)
        if subprocess.run(["bash", "-c", "command -v sha256sum"], capture_output=True).returncode:
            stub(self.bin / "sha256sum", 'shasum -a 256 "$@"\n')

        self.bundle = make_bundle()
        (self.gcs / BUNDLE).write_bytes(self.bundle)
        self.set_meta(
            **{
                "agent-mailbox-bucket": "test-mailbox",
                "agent-workspace-id": "my-workspace",
                "agent-app-resource-id": "ara-executor-1",
                "agent-executor-bundle": BUNDLE,
                "agent-executor-sha256": hashlib.sha256(self.bundle).hexdigest(),
                "agent-executor-handler": "word_count",
            }
        )

    def set_meta(self, **values):
        for key, value in values.items():
            (self.meta / key).write_text(value)

    def run_script(self):
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}")
        result = subprocess.run(
            ["bash", str(SCRIPT), getpass.getuser(), str(self.home)],
            env=env, capture_output=True, text=True, timeout=60,
        )
        # The executor is started in the background; give its marker a moment to land.
        for _ in range(20):
            if self.launched.exists():
                break
            time.sleep(0.1)
        return result

    def assert_not_started(self, result, reason):
        self.assertEqual(result.returncode, 0, "a failing lifecycle command fails the app")
        self.assertIn(reason, result.stderr)
        self.assertFalse(self.launched.exists(), "the executor must not start")

    def test_without_metadata_it_does_nothing(self):
        for key in self.meta.iterdir():
            key.unlink()
        self.assert_not_started(self.run_script(), "no agent-mailbox-bucket")

    def test_a_matching_bundle_starts_the_executor_with_the_metadata(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0)
        launched = self.launched.read_text()
        self.assertIn("workspace_executor.run_executor --handler word_count", launched)
        self.assertIn("| test-mailbox | my-workspace | ara-executor-1 |", launched)
        self.assertIn("/releases/", launched)

    def test_a_tampered_bundle_is_refused(self):
        (self.gcs / BUNDLE).write_bytes(self.bundle + b"tampered")
        self.assert_not_started(self.run_script(), "REFUSED")
        self.assertFalse((self.home / "workspace-executor/releases").exists() and any(
            (self.home / "workspace-executor/releases").iterdir()), "nothing may be unpacked")

    def test_a_verified_release_is_reused_without_downloading_again(self):
        self.run_script()
        self.launched.unlink()
        (self.gcs / BUNDLE).unlink()
        self.run_script()
        self.assertTrue(self.launched.exists())

    def test_metadata_cannot_reach_a_command_line_unchecked(self):
        cases = {
            "agent-executor-bundle": ("../../etc/passwd", "bad bundle path"),
            "agent-executor-handler": ("x; rm -rf ~", "bad handler"),
            "agent-executor-sha256": ("not-a-digest", "agent-executor-sha256"),
            "agent-mailbox-bucket": ("bucket; reboot", "bad bucket name"),
        }
        for key, (value, reason) in cases.items():
            with self.subTest(key=key):
                original = (self.meta / key).read_text()
                self.set_meta(**{key: value})
                self.assert_not_started(self.run_script(), reason)
                self.set_meta(**{key: original})


if __name__ == "__main__":
    unittest.main()
