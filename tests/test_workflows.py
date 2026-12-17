"""Static checks on .github/workflows: the CD guard rails that a YAML linter cannot see. Offline."""
import re
import unittest
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows"
WRITER_ENVS = {"dev", "test", "prod"}


def load(name):
    doc = yaml.safe_load((WF / name).read_text(encoding="utf-8"))
    doc["on"] = doc.pop(True, doc.get("on"))      # PyYAML reads the key `on` as boolean True
    return doc


def steps(doc):
    for job_id, job in doc["jobs"].items():
        for step in job.get("steps", []):
            yield job_id, job, step


def shell_of(doc, job, step):
    return (step.get("shell")
            or job.get("defaults", {}).get("run", {}).get("shell")
            or doc.get("defaults", {}).get("run", {}).get("shell"))


class WorkflowGuardRails(unittest.TestCase):
    def test_piped_commands_fail_the_step(self):
        """GitHub's default shell is `bash -e` without pipefail: `plan | tee x` would pass on a FAILED plan.
        `shell: bash` runs `bash -eo pipefail`."""
        for f in sorted(WF.glob("*.yml")):
            doc = load(f.name)
            for job_id, job, step in steps(doc):
                run = step.get("run", "")
                if re.search(r"\|\s*tee\b", run):
                    with self.subTest(workflow=f.name, job=job_id, step=step.get("name", run[:40])):
                        self.assertEqual(shell_of(doc, job, step), "bash")

    def test_writers_share_one_lock_per_environment(self):
        """Every job holding writer secrets queues on maximo-<env>, so two writers never overlap."""
        found = set()
        for f in sorted(WF.glob("*.yml")):
            doc = load(f.name)
            for job_id, job in doc["jobs"].items():
                env = str(job.get("environment", ""))
                if job.get("env", {}).get("MAXIMO_PROTECTED") != "false":
                    continue
                with self.subTest(workflow=f.name, job=job_id):
                    group = (job.get("concurrency") or doc.get("concurrency") or {}).get("group", "")
                    want = f"maximo-{env}"
                    self.assertEqual(group, want)
                    self.assertFalse((job.get("concurrency") or doc.get("concurrency"))["cancel-in-progress"])
                found.add(f.name)
        self.assertEqual(found, {"bootstrap.yml", "deploy-dev.yml", "promote.yml", "dm-package.yml"})

    def test_deploy_dev_reconciles_through_the_ledger(self):
        """A pending deploy-dev run can be cancelled by a newer one, so a run must not only deploy
        its own push's diff: it checks every dev migration and the gate skips applied ones."""
        run = "\n".join(s.get("run", "") for _j, _job, s in steps(load("deploy-dev.yml")))
        self.assertNotIn("changed --base", run)
        self.assertIn("gate", run)

    def test_promote_applies_only_on_a_fresh_apply_decision(self):
        """After waiting for approval the gate is re-checked; SKIP (applied meanwhile) must not re-apply."""
        apply = load("promote.yml")["jobs"]["apply"]
        regate = next(s for s in apply["steps"] if s.get("id") == "regate")
        self.assertRegex(regate["run"], r"\[ \"\$decision\" = APPLY \]")

    def test_tenant_jobs_stop_early_without_secrets(self):
        """DEV-only decision (docs/CI.md): test/prod have no writer secrets; say so instead of failing deep in the engine."""
        for name, job_id in (("promote.yml", "plan"), ("promote.yml", "apply"),
                             ("bootstrap.yml", "check"), ("bootstrap.yml", "apply"), ("deploy-dev.yml", "deploy")):
            with self.subTest(workflow=name, job=job_id):
                first_runs = [s.get("run", "") for s in load(name)["jobs"][job_id]["steps"] if "run" in s]
                self.assertTrue(any("MAXIMO_API_KEY" in r and "exit 1" in r for r in first_runs[:3]),
                                "missing an early secrets check")

    def test_plan_reports_on_every_pull_request(self):
        """`plan` is a required check in docs/CI.md; a paths filter would leave other PRs waiting forever."""
        pr = load("plan.yml")["on"]["pull_request"]
        self.assertFalse(pr and pr.get("paths"))

    def test_drift_is_read_only(self):
        """drift.yml holds only read-only keys and can never write to Maximo or the repo."""
        doc = load("drift.yml")
        self.assertEqual(doc["permissions"], {"contents": "read", "issues": "write"})
        job = doc["jobs"]["drift"]
        self.assertTrue(job["environment"].endswith("-readonly"))
        self.assertEqual(job["env"]["MAXIMO_PROTECTED"], "true")
        runs = "\n".join(s.get("run", "") for s in job["steps"])
        for word in ("--apply", "--yes", " apply ", "record", "git push"):
            self.assertNotIn(word, runs)

    def test_dm_package_download_is_read_only_and_create_needs_the_tick(self):
        doc = load("dm-package.yml")
        dl, cr = doc["jobs"]["download"], doc["jobs"]["create"]
        self.assertEqual((dl["environment"], dl["env"]["MAXIMO_PROTECTED"]), ("dev-readonly", "true"))
        self.assertNotIn("--apply", "\n".join(s.get("run", "") for s in dl["steps"]))
        self.assertEqual((cr["environment"], cr["if"]), ("dev", "inputs.create"))
        self.assertEqual(doc["permissions"], {"contents": "read"})
        for job in doc["jobs"].values():          # inputs reach shell only through env, never ${{ }} in run
            for step in job["steps"]:
                self.assertNotRegex(step.get("run", ""), r"\$\{\{\s*inputs\.(pkgdef|package_id|readme)")

    def test_release_is_offline(self):
        """release.yml writes only the GitHub release: no Environment, no Maximo secrets, no apply/record/push."""
        doc = load("release.yml")
        self.assertEqual(doc["permissions"], {"contents": "write"})
        self.assertEqual(doc["on"]["push"], {"tags": ["v[0-9]*"]})
        text = (WF / "release.yml").read_text(encoding="utf-8")
        for word in ("secrets.", "environment:", "MAXIMO_", "--apply", " apply ", " record ", "git push", "git tag"):
            self.assertNotIn(word, text)
        for job in doc["jobs"].values():
            for step in job["steps"]:
                self.assertNotRegex(step.get("run", ""), r"\$\{\{\s*(inputs\.|github\.ref)")

    def test_capture_reads_dev_and_pushes_only_its_branch(self):
        """capture.yml: read-only DEV key, secret scan before commit, push only to migration/<ID>, never force."""
        doc = load("capture.yml")
        self.assertEqual(doc["permissions"], {"contents": "write", "pull-requests": "write"})
        job = doc["jobs"]["capture"]
        self.assertEqual((job["environment"], job["env"]["MAXIMO_PROTECTED"]), ("dev-readonly", "true"))
        self.assertEqual(job["env"]["BRANCH"], "migration/${{ inputs.migration }}")
        runs = [s.get("run", "") for s in job["steps"]]
        text = "\n".join(runs)
        for word in ("--apply", "--yes", " record ", "--force", "push -f", "git tag", "push origin main"):
            self.assertNotIn(word, text)
        self.assertIn('push origin "HEAD:refs/heads/$BRANCH"', text)
        # branch content is data only: code from main, no credentials until the push step
        co = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout"))
        self.assertEqual((co["with"]["ref"], co["with"]["persist-credentials"]), ("main", False))
        self.assertNotIn("git checkout -B", text)
        self.assertNotRegex(text, r"git checkout [^\n]*\$BRANCH\"?\s*$")
        self.assertIn('git checkout "origin/$BRANCH" -- src migrations', text)
        token_steps = [s.get("name") for s in job["steps"]
                       if "github.token" in str(s.get("env", {})) or "secrets.GITHUB_TOKEN" in str(s.get("env", {}))]
        self.assertEqual(token_steps, ["Commit and push branch", "Open or update draft PR"])
        self.assertIn('[ "$GITHUB_REF" = refs/heads/main ]', text)
        # branch data may not hold symlinks/submodules (they could redirect writes outside src/, migrations/)
        self.assertIn('$1 == "120000" || $1 == "160000"', text)
        self.assertNotIn("rsync -a", text)
        self.assertEqual(text.count("--no-links"), 2)
        names = [s.get("name", "") for s in job["steps"]]
        self.assertLess(names.index("Secret scan before commit"), names.index("Commit and push branch"))
        self.assertTrue(any("MAXIMO_API_KEY" in r and "exit 1" in r for r in runs[:2]), "missing an early secrets check")
        for step in job["steps"]:
            self.assertNotRegex(step.get("run", ""), r"\$\{\{\s*(inputs\.|github\.actor)")
        self.assertEqual({k for k in doc["on"]["workflow_dispatch"]["inputs"]},
                         {"migration", "items", "data_os", "data_key", "data_select", "data_where", "data_limit"})


if __name__ == "__main__":
    unittest.main()
