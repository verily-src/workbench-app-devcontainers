"""The sandbox image: what the harness files and the agent-sandbox feature expect of it."""
import re
import unittest
from pathlib import Path

import yaml

FEATURES = Path(__file__).resolve().parents[2] / "features" / "src"
FEATURE = FEATURES / "opencode-harness"
DOCKERFILE = (FEATURE / "sandbox" / "Dockerfile").read_text()


class SandboxImageTests(unittest.TestCase):
    def test_everything_copied_into_the_image_ships_with_a_feature(self):
        # The build context is the app folder, where the platform puts features/src under .devcontainer/features.
        sources = re.findall(r"^COPY (?:--\S+ )*(\S+) (\S+)", DOCKERFILE, re.M)
        self.assertTrue(sources)
        for source, _ in sources:
            self.assertTrue(source.startswith(".devcontainer/features/"), source)
            self.assertTrue((FEATURES / source[len(".devcontainer/features/"):]).exists(), source)

    def test_the_agent_sandbox_files_land_where_agent_sandbox_and_the_hook_look(self):
        targets = {target for _, target in re.findall(r"^COPY (?:--\S+ )*(\S+) (\S+)", DOCKERFILE, re.M)}
        self.assertIn("/opt/agent-sandbox/instructions.md", targets)
        self.assertIn("/opt/agent-sandbox/data-probe.py", targets)
        hook = (FEATURE / "harnesses" / "opencode-config.sh").read_text()
        self.assertIn('"/opt/agent-sandbox/instructions.md"', hook)
        selftest = (FEATURES / "agent-sandbox" / "selftest.sh").read_text()
        self.assertIn("/opt/agent-sandbox/data-probe.py", selftest)

    def test_the_skills_land_in_opencodes_global_skills_folder_and_the_agent_cannot_change_them(self):
        # Root-owned (no --chown), in a sticky folder the agent cannot rename them out of.
        self.assertIn("COPY .devcontainer/features/agent-sandbox/sandbox/skills "
                      "/sandbox/.config/opencode/skills\n", DOCKERFILE)
        self.assertIn("install -d -m 1777 /sandbox/.config/opencode", DOCKERFILE)
        self.assertNotIn("--chown=sandbox:sandbox .devcontainer/features/agent-sandbox/sandbox/skills", DOCKERFILE)
        # useradd creates /sandbox: a COPY into it first would leave it root's.
        self.assertLess(DOCKERFILE.index("useradd"), DOCKERFILE.index("/sandbox/.config/opencode/skills"))

    def test_the_harnesses_name_programs_the_image_has(self):
        opencode = yaml.safe_load((FEATURE / "harnesses" / "opencode.yaml").read_text())
        self.assertEqual(opencode["binaries"], ["/opt/opencode/.opencode/bin/opencode"])
        self.assertIn("ln -s /opt/opencode/.opencode/bin/opencode /usr/local/bin/opencode", DOCKERFILE)
        # The data rules name the real interpreter this venv resolves to.
        self.assertIn("python3 -m venv /opt/venv", DOCKERFILE)

    def test_the_image_pins_opencode_and_runs_as_the_sandbox_user(self):
        self.assertRegex(DOCKERFILE, r"ARG OPENCODE_VERSION=\d+\.\d+\.\d+")
        self.assertIn("useradd --uid 1500", DOCKERFILE)
        self.assertIn("USER sandbox", DOCKERFILE)

    def test_the_opencode_download_is_checked_against_a_pinned_checksum(self):
        self.assertRegex(DOCKERFILE, r"ARG OPENCODE_SHA256=[0-9a-f]{64}\n")
        self.assertIn("releases/download/v${OPENCODE_VERSION}/opencode-linux-x64-baseline.tar.gz", DOCKERFILE)
        self.assertIn('echo "${OPENCODE_SHA256}  /tmp/opencode.tar.gz" | sha256sum -c -', DOCKERFILE)
        self.assertLess(DOCKERFILE.index("sha256sum -c"), DOCKERFILE.index("tar -xzf /tmp/opencode.tar.gz"))
        self.assertNotIn("opencode.ai/install", DOCKERFILE, "no installer script is run unchecked")

    def test_the_python_packages_are_pinned(self):
        for package in re.findall(r"pip install --no-cache-dir ([^\\\n]+)", DOCKERFILE)[0].split():
            self.assertRegex(package, r"==\d", package)



class DataClientTests(unittest.TestCase):
    def test_the_sandbox_has_both_google_client_libraries_the_agent_is_told_about(self):
        dockerfile = (Path(__file__).resolve().parents[2] / "features" / "src" / "opencode-harness" / "sandbox" / "Dockerfile").read_text()
        for package in ("google-cloud-bigquery==", "google-cloud-storage=="):
            self.assertIn(package, dockerfile, package)
        self.assertIn("agent-sandbox/sandbox/wbstorage.py /opt/venv/lib/python3.11/site-packages/wbstorage.py", dockerfile)
        self.assertIn("agent-sandbox/sandbox/wbdata.py /opt/venv/lib/python3.11/site-packages/wbdata.py", dockerfile)


if __name__ == "__main__":
    unittest.main()
