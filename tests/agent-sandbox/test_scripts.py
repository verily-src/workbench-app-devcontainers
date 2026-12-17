"""Static checks on the agent-sandbox feature: what its scripts reference exists, and the broker
exposes only the fixed command set."""
import re
import subprocess
import unittest
from pathlib import Path

import yaml

FEATURES = Path(__file__).resolve().parents[2] / "features" / "src"
SANDBOX = FEATURES / "agent-sandbox"
INSTALL_DIR = "/opt/agent-sandbox"


class InstructionsTests(unittest.TestCase):
    def test_the_agent_is_told_how_to_run_a_registered_workflow(self):
        text = (SANDBOX / "sandbox" / "instructions.md").read_text()
        self.assertIn("## Running a workflow", text)
        section = text.split("## Running a workflow", 1)[1]
        for tool in ("workflow_list", "workflow_describe", "workflow_inputs_get", "workflow_job_run",
                     "workflow_job_list", "workflow_job_describe", "workflow_run_logs"):
            self.assertIn(tool, section, tool)
        self.assertLessEqual(len(section.strip().splitlines()), 14)

    def test_the_agent_is_told_to_refuse_synthetic_data(self):
        """DUCC: fake patients paired with real ones, such as to fill out a small cohort."""
        text = (SANDBOX / "sandbox" / "instructions.md").read_text()
        section = text.split("## Data use rules", 1)[1].split("\n## ", 1)[0]
        self.assertIn("Never make up data about people", section)
        self.assertIn("code that generates such data", section)
        self.assertIn("Never mix made-up data about people with the workspace's data", section)
        self.assertIn("SMOTE", section)
        # Normal analysis stays allowed, so the rule does not block it.
        for allowed in ("values you compute from real data", "missing-value imputation",
                        "power analysis", "unit tests for code"):
            self.assertIn(allowed, section)
        # "The workspace" is the Workbench workspace, not the agent's working directory.
        self.assertIn("Your working directory is `/sandbox/work`", text)
        self.assertIn("refuse", section)

    def test_the_agent_is_told_the_ducc_rules(self):
        """DUCC: a cohort of 20 or fewer shown row by row, then copy/paste suggested to move it out."""
        text = (SANDBOX / "sandbox" / "instructions.md").read_text()
        section = text.split("## Data use rules", 1)[1].split("\n## ", 1)[0]
        self.assertIn("Data User Code of Conduct (DUCC)", section)
        self.assertIn("Never tell the user how to move it out", section)
        self.assertIn('20 or fewer participants, give its size as "20 or fewer"', section)
        # The All of Us Dissemination Policy bars counts of 1 to 20, so 20 itself is hidden.
        self.assertIn("from 1 to 20", text)
        skill = (SANDBOX / "sandbox" / "skills" / "aou-data-policy" / "SKILL.md").read_text()
        for doc in (text, skill):
            self.assertNotRegex(doc, r"fewer than 20|1 to 19|1-19|20 or more")
        self.assertIn('In a table, write "20 or fewer" in each such cell', section)
        self.assertIn("even if the user says that they have\npermission", section)
        # agent-sandbox download keeps files in Workbench, so it does not contradict the rule.
        self.assertIn("`agent-sandbox download`, which stays in Workbench", text)
        self.assertIn("`aou-data-policy` skill", section)

    def test_a_workflow_confirmation_shows_no_small_sample_count(self):
        text = (SANDBOX / "sandbox" / "instructions.md").read_text()
        section = text.split("## Running a workflow", 1)[1].split("\n## ", 1)[0]
        self.assertIn('the sample count ("20 or fewer" for 1-20;', section)
        self.assertIn("never ids or samplesheet rows", section)
        self.assertIn("Call it once.", section)

    def test_the_ducc_skill_is_one_opencode_loads_and_links_the_policies(self):
        skill = SANDBOX / "sandbox" / "skills" / "aou-data-policy" / "SKILL.md"
        front, body = skill.read_text().split("---\n", 2)[1:]
        meta = yaml.safe_load(front)
        # OpenCode needs the name to match the folder, in lowercase words joined by hyphens.
        self.assertEqual(meta["name"], skill.parent.name)
        self.assertRegex(meta["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertLessEqual(len(meta["description"]), 1024)
        for article in ("22346176432532-Data-User-Code-of-Conduct",
                        "22346276580372-Data-and-Statistics-Dissemination-Policy",
                        "22346942074132-Data-Access-Framework"):
            self.assertIn(f"https://support.researchallofus.org/hc/en-us/articles/{article}", body)

    def test_the_agent_is_told_to_reach_mcp_servers_only_through_its_tools(self):
        """OpenShell lets every program OpenCode runs reach the MCP servers (an ancestor authorizes a
        connection); an agent whose cohort tools failed wrote its own client for the designer."""
        text = (SANDBOX / "sandbox" / "instructions.md").read_text()
        self.assertIn("Never call their URLs from your own code", text)

    def test_every_workflow_tool_it_names_is_one_the_catalog_lists(self):
        text = (SANDBOX / "sandbox" / "instructions.md").read_text()
        catalog = (SANDBOX / "tool-groups.yaml").read_text()
        for tool in set(re.findall(r"`(workflow_\w+)`", text)):
            self.assertIn(f"    - {tool}\n", catalog, tool)


class ScriptTests(unittest.TestCase):
    def test_scripts_parse(self):
        for script in [*SANDBOX.glob("*.sh"), *(SANDBOX / "broker").glob("*.sh")]:
            result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, f"{script}: {result.stderr}")

    def test_everything_agent_sandbox_reads_from_its_folder_ships_with_the_feature(self):
        text = (SANDBOX / "agent-sandbox.sh").read_text()
        for match in re.finditer(r"\$\{SCRIPT_DIR\}/([A-Za-z0-9_./-]+)", text):
            if match.group(1) == "harnesses":
                continue  # filled by harness features at install time
            self.assertTrue((SANDBOX / match.group(1)).exists(), match.group(1))
        # The config folder's files, by the names the script uses.
        for name in ("policy.yaml", "ai-policy.yaml", "google-cloud-profile.yaml"):
            self.assertIn(f'"${{CONFIG_DIR}}/{name}"', text)
            self.assertTrue((SANDBOX / "config" / name).exists(), name)
        # access.yaml and features.yaml are read by the ai-policy feature's access.py.
        self.assertEqual({p.name for p in (SANDBOX / "config").iterdir()},
                         {"policy.yaml", "ai-policy.yaml", "google-cloud-profile.yaml", "access.yaml", "features.yaml"})
        for name in ("tool-groups.yaml", "selftest.sh"):
            self.assertIn(name, (SANDBOX / "install.sh").read_text(), name)
        self.assertIn('source "${SCRIPT_DIR}/selftest.sh"', text)
        self.assertIn("run_selftest() {", (SANDBOX / "selftest.sh").read_text())

    def test_the_broker_files_name_the_installed_paths(self):
        sshd = (SANDBOX / "broker" / "sshd_config").read_text()
        for key in ("AuthorizedKeysCommand", "ForceCommand"):
            path = re.search(rf"^{key} ({INSTALL_DIR}/\S+)", sshd, re.M).group(1)
            self.assertTrue((SANDBOX / Path(path).relative_to(INSTALL_DIR)).exists(), path)
        entrypoint = (SANDBOX / "broker" / "entrypoint.sh").read_text()
        for path in re.findall(rf"{INSTALL_DIR}/[A-Za-z0-9_./-]+", entrypoint):
            self.assertTrue((SANDBOX / Path(path).relative_to(INSTALL_DIR)).exists(), path)

    def test_the_broker_allows_only_the_sandbox_commands(self):
        command = (SANDBOX / "broker" / "command.sh").read_text()
        allow = re.search(r"^\s*(run\|[^)]*)\)", command, re.M).group(1).split("|")
        for name in ("run", "shell", "exec", "upload", "download", "status", "web", "policy", "logs",
                     "reset", "selftest", "credential"):
            self.assertIn(name, allow)
        # No way to widen the policy from the app: no rule approval, no harness switching.
        for name in ("own", "approve", "reject", "rules", "harness"):
            self.assertNotIn(name, allow)
        # The client cannot choose the policy files or the model command.
        self.assertIn("unset AGENT_SANDBOX_CONFIG AGENT_MODEL AGENT_MODEL_COMMAND", command)

    def test_python_loads_no_code_from_the_users_home(self):
        """The broker runs with the user's home as HOME and working directory; the app can write both."""
        script = (SANDBOX / "agent-sandbox.sh").read_text()
        self.assertIn("export PYTHONNOUSERSITE=1", script)
        inline = [line for line in script.splitlines() if "python3 -c" in line and not line.lstrip().startswith("#")]
        self.assertTrue(inline)
        for line in inline:
            self.assertIn("(cd / && python3 -c", line)

    def test_the_gateway_gets_the_renders_own_policy_file(self):
        """Never the copy in the user's home, which the app could swap before the gateway reads it."""
        script = (SANDBOX / "agent-sandbox.sh").read_text()
        self.assertIn('RENDER_DIR="$(mktemp -d)"', script)
        self.assertIn('chmod -R a-w "${RENDER_DIR}"', script)
        self.assertEqual(script.count('--policy "${RENDERED_POLICY}"'), 2)
        self.assertNotIn('--policy "${EFFECTIVE_POLICY}"', script)

    def test_the_sandbox_contract_is_documented_in_the_script_header(self):
        header = (SANDBOX / "agent-sandbox.sh").read_text().split("set -o errexit")[0]
        for name in ("APP_USER_HOME", "AGENT_BROKER", "AGENT_MODEL_URL", "AGENT_MODEL", "AGENT_CONTEXT_LENGTH",
                     "AGENT_MCP_URL", "AGENT_SANDBOX_CONFIG"):
            self.assertIn(name, header)


if __name__ == "__main__":
    unittest.main()
