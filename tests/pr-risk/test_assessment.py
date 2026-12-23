"""Public CLI and measurement behavior on disposable Git histories."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/pr-risk/scripts"))

import measures
import report
import risk
import scoring
import treemap
from changes import Change, history_entries

SCRIPTS = Path(measures.__file__).resolve().parent


class Assessment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.root), GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "-b", "main")

    def git(self, *args, **env):
        return subprocess.check_output(["git", *args], cwd=self.repo, env={**self.env, **env}).decode().strip()

    def write(self, path, text):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text.encode() if isinstance(text, str) else text)
        return file

    def commit(self, day=1, author="a"):
        self.git("add", "-A")
        stamp = f"2026-04-{day:02d}T00:00:00Z"
        self.git("-c", f"user.name={author}", "-c", f"user.email={author}@example.invalid",
                 "commit", "-qm", "fixture", GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
        return self.git("rev-parse", "HEAD")

    def run_cli(self, *args, env=None):
        out = Path(tempfile.mkdtemp(dir=self.root))
        result = subprocess.run([sys.executable, "-IB", str(SCRIPTS / "assess.py"), "--out", str(out), *args],
                                cwd=self.repo, env={**self.env, **(env or {})}, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads((out / "assessment.json").read_text())
        ET.parse(out / "treemap.svg")
        return report, out

    def test_full_ci_and_local_agent(self):
        self.write("app/validation.py", "def validation_tests(x):\n    return x > 0\n")
        self.write("app/orders.py", "from .validation import validation_tests\n\ndef check(x):\n"
                   "    return validation_tests(x)\n\ndef submit(x):\n    if check(x):\n        ledger.charge(x)\n")
        self.write("tests/test_orders.py", "from app.orders import check\nassert check(10)\n")
        self.write(".github/workflows/check.yml", "steps: [{run: pytest}]\n")
        self.write("unused.js", "export const a = 1;\n")
        self.commit(1)
        self.write("app/orders.py", (self.repo / "app/orders.py").read_text() + "\n")
        base = self.commit(2, "b")
        self.write("app/orders.py", "from .validation import validation_tests\n\ndef check(x):\n"
                   "    if verification_tests(x):\n        return True\n    return validation_tests(x)\n\n"
                   "def submit(x):\n    if check(x):\n        ledger.charge(x)\n")
        self.write("app/extra.js", "const a = 1;\n")
        (self.repo / "unused.js").unlink()
        head = self.commit(5)
        summary, output = self.root / "job", self.root / "output"
        scope = ["--base", base, "--head", head]
        got, folder = self.run_cli(*scope, "--ci", env={"GITHUB_STEP_SUMMARY": str(summary),
                                                       "GITHUB_OUTPUT": str(output)})
        self.assertEqual(got["review"]["orchestrator"], "static")
        self.assertEqual(output.read_text(), f'risk={got["assessment"]["grade"]}\n')
        self.assertNotIn("](treemap.svg)", summary.read_text())
        self.assertEqual({p.name for p in folder.iterdir()}, {"report.md", "treemap.svg", "assessment.json"})
        m = got["metrics"]
        order = next(f for f in m["files"] if f["path"] == "app/orders.py")
        self.assertEqual(order["churn"], dict(commits=2, authors=2, age_days=3.0))
        self.assertEqual([f["name"] for f in order["functions"]], ["check"])
        self.assertEqual((order["functions"][0]["before"], order["functions"][0]["after"]), (1, 2))
        self.assertEqual((order["after"]["fan_in"], order["after"]["fan_out"]), (1, 1))
        self.assertEqual(m["terms"][0]["similar"], "validation")
        self.assertEqual(m["terms"][0]["term"], "verification")
        self.assertEqual(m["tests"], ["tests/test_orders.py"])
        self.assertNotIn("example.invalid", json.dumps(got))
        self.assertNotIn("ledger.charge", json.dumps(got))
        brief, temp = self.run_cli(*scope, "--brief")
        packet = (temp / "review-prompt.txt").read_text()
        for text in ("ledger.charge", "assert check(10)", "return x > 0", "pytest"):
            self.assertIn(text, packet)
        self.assertEqual(brief["metrics"], m)
        dims = {d: dict(score=3, reason="One predicate changed.", remediation=f"Check {d}.")
                for d in scoring.QUESTIONS}
        opinion = {"summary": "Check the accepted range.", "dimensions": dims, "risks": [
            dict(file="app/orders.py", line=4, kind="Order validation", probability="possible",
                 severity="high", discoverability="hard", trigger="Input at the boundary.",
                 impact="An invalid order is charged.", gap="Only positive inputs are tested.",
                 check="Verify zero is rejected.")],
            "terms": [{"term": "verification", "definition": "An extra order check.", "previous": ""}]}
        session = json.loads((temp / "session.json").read_text())
        session["skipped"] = {k: "No access" for k in session["skipped"]}
        session["orchestrator"] = "Example host"
        (temp / "session.json").write_text(json.dumps(session))
        (temp / "reviews/astra.json").write_text(json.dumps(opinion))
        dims["probability"]["score"] = 9
        (temp / "reviews/neon.json").write_text(json.dumps(opinion))
        command = [sys.executable, "-IB", str(SCRIPTS / "assess.py"), *scope, "--panel", str(temp)]
        subprocess.run(command, cwd=self.repo, env=self.env, capture_output=True, check=True)
        check = json.loads((temp / "challenges/neon.txt").read_text().split("\n\n", 1)[1])
        self.assertEqual(list(check["prior"]), ["probability"])
        (temp / "challenges/astra.json").write_text("malformed")
        dims["probability"]["score"] = 5
        (temp / "challenges/neon.json").write_text(json.dumps({"dimensions": {"probability": dims["probability"]}}))
        subprocess.run(command, cwd=self.repo, env=self.env, capture_output=True, check=True)
        packet = json.loads((temp / "orchestrator-prompt.txt").read_text().split("\n\n", 1)[1])
        self.assertEqual(packet["unresolved"], [])
        (temp / "decision.json").write_text(json.dumps(dict(opinion, overall=8, mitigations=["Verify rejection."])))
        brief_dir = temp
        final, temp = self.run_cli(*scope, "--review", str(temp))
        self.assertEqual(final["assessment"]["grade"], "high")
        self.assertEqual(final["review"]["reviewers"]["neon"]["status"], "reviewed")
        self.assertEqual(final["review"]["orchestrator"], "Example host")
        self.assertEqual(final["review"]["challenges"]["astra"]["status"], "invalid reply, original retained")
        comment = (temp / "comment.md").read_text()
        self.assertIn(head, comment)
        self.assertNotIn("](treemap.svg)", comment)
        self.assertIn("Verify rejection.", comment)
        markdown = (temp / "report.md").read_text()
        for text in ("An extra order check.", "Verify rejection.", "probability 9 → 5", "Astra | Neon",
                     "| Probability | **medium** · 5/10 | 3/10 | 5/10 |", "**Overall** | **high** · 8/10"):
            self.assertIn(text, markdown)
        (brief_dir / "challenges/neon.json").unlink()
        result = subprocess.run([*command[:-2], "--review", str(brief_dir)], cwd=self.repo, env=self.env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Refresh --panel", result.stderr)
        # A corrected first pass cannot inherit a reply to a different question.
        (brief_dir / "challenges/neon.json").write_text(json.dumps({"dimensions": {"probability": dims["probability"]}}))
        dims["probability"]["score"] = 8
        (brief_dir / "reviews/neon.json").write_text(json.dumps(opinion))
        subprocess.run(command, cwd=self.repo, env=self.env, capture_output=True, check=True)
        refreshed = json.loads((brief_dir / "orchestrator-prompt.txt").read_text().split("\n\n", 1)[1])
        self.assertEqual(refreshed["reviews"]["neon"]["dimensions"]["probability"]["score"], 8)
        self.assertIn("stale", refreshed["challenges"]["neon"]["status"])

    def test_local_session_cannot_mix_revisions(self):
        self.write("a.py", "pass\n")
        self.commit()
        self.write("a.py", "print('before')\n")
        _, folder = self.run_cli("--base", "HEAD", "--brief")
        self.write("a.py", "print('after')\n")
        result = subprocess.run([sys.executable, "-IB", str(SCRIPTS / "assess.py"), "--base", "HEAD",
                                 "--panel", str(folder)], cwd=self.repo, env=self.env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"differs from the review brief", result.stderr)

    def test_worktree_index_untracked_and_safe_paths(self):
        self.write("clean.py", "print(1)\n")
        self.write("before.md", "kept\n")
        self.write("type.txt", "regular\n")
        self.write("z-last.py", "print(0)\n")
        self.write(".gitignore", "ignored.txt\n")
        self.commit()
        self.git("mv", "before.md", "after.md")
        self.write("clean.py", "print(2)\n")
        self.git("add", "clean.py")
        self.write("clean.py", "print(3)\nprint(4)\n")
        self.write("z-last.py", "print(0)\nprint(1)\n")
        self.write("ignored.txt", "ignored\n")
        self.write(".env", "PASSWORD=do-not-share\n")
        self.write("package-lock.json", "generated-content\n")
        self.write("bin.dat", b"\x00do-not-share")
        self.write("source | <1>&.ts", "export const value = 4;\n")
        self.write("tests/\nnew.py", "pass\n")
        outside = self.root / "outside"
        outside.write_text("do-not-share")
        (self.repo / "type.txt").unlink()
        (self.repo / "type.txt").symlink_to(outside)
        status = self.git("status", "--porcelain")
        got, temp = self.run_cli("--base", "HEAD", "--brief")
        self.assertEqual(status, self.git("status", "--porcelain"))
        files = {r["path"]: r for r in got["metrics"]["files"]}
        self.assertNotIn("ignored.txt", files)
        self.assertEqual(files["after.md"]["old_path"], "before.md")
        self.assertEqual(files["clean.py"]["added"], 2)
        self.assertEqual(files["clean.py"]["modified"], 1)
        self.assertEqual(files["z-last.py"]["added"], 1)
        self.assertEqual(files["z-last.py"]["deleted"], 0)
        self.assertEqual(files["tests/\nnew.py"]["added"], 1)
        for p in (".env", "bin.dat", "package-lock.json", "type.txt"):
            self.assertTrue(files[p]["excluded"])
        packet = (temp / "review-prompt.txt").read_text()
        self.assertNotIn("do-not-share", packet)
        self.assertNotIn("generated-content", packet)
        self.assertIn("print(4)", packet)
        svg = (temp / "treemap.svg").read_text()
        self.assertIn("source | &lt;1&gt;&amp;.ts", svg)
        self.assertIn("after.md", svg)
        self.assertNotIn("before.md", svg)
        for color in treemap.COLORS:
            self.assertIn(color, svg)

    def test_merge_base_and_committed_scope(self):
        self.write("index.ts", "import { foo } from './foo';\nfoo();\n")
        self.write("foo.ts", "export function foo() { return 3; }\n")
        base = self.commit()
        self.git("checkout", "-qb", "feature")
        self.write("foo.ts", "import { thing } from 'external';\n"
                   "export function foo() { if (thing()) return 1; return 3; }\n")
        head = self.commit(2)
        self.git("checkout", "-q", "main")
        self.write("not-on-feature.ts", "nothing\n")
        self.commit(4)
        self.write("dirty.ts", "nothing\n")
        got, _ = self.run_cli("--base", "main", "--head", head)
        m = got["metrics"]
        self.assertEqual(m["base"], base)
        self.assertEqual(m["diffusion"]["entropy"], 0)
        self.assertEqual(len(m["files"]), 1)
        self.assertEqual(m["files"][0]["after"]["fan_in"], 1)
        self.assertEqual(m["files"][0]["after"]["fan_out"], 1)
        self.assertEqual(m["files"][0]["functions"][0]["delta"], 1)
        self.assertEqual(m["files"][0]["relative_size"], 3)

    def test_untracked_replacement_keeps_both_sides_and_history(self):
        self.write("app.py", "def old(): return 1\n")
        self.commit()
        self.git("rm", "--cached", "app.py")
        self.write("app.py", "def new(): return 2\n")
        got, temp = self.run_cli("--base", "HEAD", "--brief", "--days", "3650")
        row = got["metrics"]["files"][0]
        self.assertEqual((row["status"], row["added"], row["deleted"], row["modified"]), ("M", 1, 1, 1))
        self.assertEqual(row["churn"]["commits"], 1)
        self.assertEqual({fn["name"] for fn in row["functions"]}, {"old", "new"})
        prompt = (temp / "review-prompt.txt").read_text()
        self.assertIn("-def old()", prompt)
        self.assertIn("+def new()", prompt)

    def test_inline_credentials_are_omitted_from_patches_and_test_context(self):
        token = "ghp_" + "a" * 36
        self.write("tests/test_app.py", f"sample = '{token}'\n")
        self.write("config.py", "token = '" + "AKIA" + "Z" * 16 + "'\n")
        self.commit()
        self.write("config.py", "token = None\n")
        self.write("app.py", "pass\n")
        self.write("settings.py", f"api_key = '{'example' * 4}'\n")
        self.write("infra.tfvars", "sensitive = 'marker-on-disk'\n")
        self.write("app.yml", "password: " + "q" * 30 + "\n")
        self.write("windows.yml", "password: " + "w" * 30 + "\r\n")
        self.write("tests/test_app.yml", "password: " + "v" * 30 + " # config\r\n")
        self.write("connect.py", "url = 'postgres://" + "admin:secret@host.invalid/db'\n")
        self.commit(2)
        got, temp = self.run_cli("--base", "HEAD~", "--head", "HEAD", "--brief")
        files = {r["path"]: r["excluded"] for r in got["metrics"]["files"]}
        self.assertEqual(files["config.py"], "possible embedded credential")
        self.assertEqual(files["settings.py"], "possible embedded credential")
        self.assertEqual(files["infra.tfvars"], "sensitive path")
        self.assertEqual(files["app.yml"], "possible embedded credential")
        self.assertEqual(files["windows.yml"], "possible embedded credential")
        self.assertEqual(files["tests/test_app.yml"], "possible embedded credential")
        self.assertEqual(files["connect.py"], "possible embedded credential")
        prompt = (temp / "review-prompt.txt").read_text()
        for secret in (token, "AKIA" + "Z" * 16, "example" * 4, "q" * 30, "w" * 30, "v" * 30,
                       "marker-on-disk", "admin:secret@host"):
            self.assertNotIn(secret, prompt)

    def test_no_changes_docs_and_deletions(self):
        self.write("README.md", "Old\n")
        self.write("lib/a.py", "def retired():\n    return 1\n")
        self.commit()
        empty, _ = self.run_cli("--base", "HEAD", "--head", "HEAD")
        self.assertEqual(empty["assessment"]["grade"], "trivial")
        self.write("README.md", "New\n")
        docs, _ = self.run_cli("--base", "HEAD")
        self.assertEqual(docs["assessment"]["grade"], "trivial")
        (self.repo / "lib/a.py").unlink()
        got, folder = self.run_cli("--base", "HEAD")
        self.assertEqual(got["metrics"]["diffusion"]["entropy"], 1.0)
        self.assertEqual(got["metrics"]["files"][1]["functions"][0]["after"], 0)
        self.assertIn("lib/a.py", (folder / "treemap.svg").read_text())

    def test_exclusions_and_safe_summary(self):
        self.write(".env", "secret=not-for-the-model\n")
        self.write("ordinary.txt", "text\n")
        self.commit()
        self.write(".env", "secret=not-for-the-model-2\n")
        self.write("ordinary.txt", "x" * 1_100_000)
        self.write("tests/__snapshots__/ui.snap", "snapshot-omitted\n")
        self.write("pb/model.go", "// Code generated by a compiler. DO NOT EDIT.\npackage autogenerated\n")
        self.write("service.js", "const label = document.body;\nlabel.innerHTML = rawContent;\n")
        self.write("sitecustomize.py", "raise Exception('do-not-execute')\n")
        self.commit(2)
        got, folder = self.run_cli("--base", "HEAD~", "--head", "HEAD", "--brief")
        self.assertEqual(got["assessment"]["grade"], "high")
        self.assertEqual(got["metrics"]["diffusion"]["lines"], 3)
        self.assertEqual(next(f for f in got["metrics"]["files"] if f["path"] == "ordinary.txt")["excluded"],
                         "oversized")
        prompt = (folder / "review-prompt.txt").read_text()
        self.assertNotIn("not-for-the-model", prompt)
        self.assertNotIn("snapshot-omitted", prompt)
        self.assertNotIn("package autogenerated", prompt)
        self.assertNotIn("x" * 500, prompt)

    def test_history_window_and_renames(self):
        self.write("before.py", "def stable():\n    return 3\n")
        self.commit(1)
        self.git("mv", "before.py", "after.py")
        self.commit(11)
        scope = ["--base", "HEAD~", "--head", "HEAD"]
        recent, _ = self.run_cli(*scope, "--days", "7")
        older, _ = self.run_cli(*scope, "--days", "30")
        self.assertEqual(recent["metrics"]["files"][0]["churn"]["commits"], 0)
        record = older["metrics"]["files"][0]
        self.assertEqual(record["old_path"], "before.py")
        self.assertEqual(record["churn"]["age_days"], 10.0)
        self.assertEqual(record["functions"], [])

    def test_each_patch_gets_metrics_and_large_packets_mark_omissions(self):
        self.write("base.txt", "initial\n")
        self.commit()
        for n in range(55):
            self.write(f"file{n}.py", f"value = {n}\n")
        for total in (55, 81):
            if total == 81:
                for n in range(55, total):
                    self.write(f"file{n}.py", f"value = {n}\n")
            _, temp = self.run_cli("--base", "HEAD", "--brief")
            packet = json.loads((temp / "review-prompt.txt").read_text().split("\n\n", 1)[1])
            self.assertEqual(packet["patch_truncated"], total > 80)
            self.assertEqual(len(packet["patches"]), min(80, total))
            self.assertEqual({p["file"] for p in packet["patches"]}, {f["path"] for f in packet["files"]})

    def test_readable_source_replacing_excluded_content(self):
        self.write("binary.py", b"\x00private-base")
        self.write("auto.py", "# Code generated by a compiler. DO NOT EDIT.\nprivate_base = 10\n")
        (self.repo / "link.py").symlink_to("auto.py")
        self.commit()
        (self.repo / "link.py").unlink()
        for name in ("auto.py", "binary.py", "link.py"):
            self.write(name, "def new_function(): return 1\n")
        self.commit(2)
        got, temp = self.run_cli("--base", "HEAD~", "--head", "HEAD", "--brief")
        for row in got["metrics"]["files"]:
            self.assertTrue(row["unmeasured_base"])
            self.assertFalse(row["excluded"])
            self.assertEqual(row["added"], 1)
            self.assertEqual(row["functions"][0]["name"], "new_function")
        prompt = (temp / "review-prompt.txt").read_text()
        self.assertNotIn("private_base", prompt)
        self.assertIn("new_function", prompt)

    def test_rename_out_of_excluded_path_never_discloses_deletions(self):
        safe = "def safe(): return 1\n" + "# context\n" * 40
        self.write("generated/tools.py", "token = 'ghp_" + "q" * 36 + "'\n" + safe)
        self.commit()
        self.git("mv", "generated/tools.py", "tools.py")
        self.write("tools.py", safe)
        self.commit(2)
        got, temp = self.run_cli("--base", "HEAD~", "--head", "HEAD", "--brief")
        row = got["metrics"]["files"][0]
        self.assertEqual((row["status"], row["added"], row["deleted"]), ("R", 41, 0))
        self.assertTrue(row["unmeasured_base"])
        prompt = (temp / "review-prompt.txt").read_text()
        self.assertNotIn("q" * 36, prompt)
        self.assertIn("def safe()", prompt)

    def test_changed_tests_and_pipelines_get_excerpt_priority(self):
        for i in range(10):
            self.write(f"tests/test_order_{i}.py", "assert True\n")
            self.write(f".github/workflows/order_{i}.yml", "name: other\n")
        self.commit()
        self.write("order.py", "pass\n")
        self.write("tests/test_order_z.py", "assert 1\n")
        self.write(".github/workflows/order_z.yml", "name: changed\n")
        _, temp = self.run_cli("--base", "HEAD", "--brief")
        packet = json.loads((temp / "review-prompt.txt").read_text().split("\n\n", 1)[1])
        context = packet["test_and_ci_excerpts"]
        self.assertEqual(len(context), 9)
        self.assertIn("tests/test_order_z.py", context)
        self.assertIn(".github/workflows/order_z.yml", context)

    def test_install_workflow_no_overwrite(self):
        sha = "a" * 40
        path = self.repo / ".github/workflows/pr-risk.yml"
        command = [str(SCRIPTS / "install-action"), sha]
        subprocess.run(command, cwd=self.repo, env=self.env, capture_output=True, check=True)
        self.assertIn("seekayel/skills/skills/pr-risk@" + sha, path.read_text())
        self.assertIn("pull-requests: write", path.read_text())
        self.assertIn("secrets.PR_RISK_OPENAI_API_KEY", path.read_text())
        self.assertNotIn("secrets.OPENAI_API_KEY", path.read_text())
        self.assertIn("persist-credentials: false", path.read_text())
        self.assertNotIn("pull_request_target", path.read_text())
        path.write_text("keep this")
        result = subprocess.run(command, cwd=self.repo, env=self.env, capture_output=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(path.read_text(), "keep this")


class Policy(unittest.TestCase):
    def test_empty_commits_in_unfiltered_history(self):
        log = b"\x001\0auser\0\napp.py\0\x002\0auser\0\x003\0auser\0\napp.py\0"
        self.assertEqual(list(history_entries(log)), [("app.py", 1, b"auser"), ("app.py", 3, b"auser")])

    def test_guides_cannot_shadow_importable_modules(self):
        sources = {"scripts/local.py": set(), "scripts/measures.py": set(),
                   "references/local.md": None, "references/measures.md": None,
                   "scripts/assess.py": measures.imports("scripts/assess.py", "import local\nfrom measures import measure")}
        inbound, outbound = measures.graph(sources)
        self.assertEqual(inbound["scripts/local.py"], {"scripts/assess.py"})
        self.assertEqual(outbound["scripts/assess.py"], {"scripts/local.py", "scripts/measures.py"})

    def test_callers_do_not_cross_language_boundaries(self):
        sources = {"settings.py": set(), "settings.ts": set(),
                   "api.py": {"settings"}, "app.ts": {"./settings"}}
        inbound, _ = measures.graph(sources)
        self.assertEqual(inbound["settings.py"], {"api.py"})
        self.assertEqual(inbound["settings.ts"], {"app.ts"})

    def test_explicit_header_matches_even_when_source_has_the_same_name(self):
        sources = {"lib/widget.h": set(), "lib/widget.cpp": {"widget.h"}, "lib/client.cpp": {"widget.h"}}
        inbound, _ = measures.graph(sources)
        self.assertEqual(inbound["lib/widget.h"], {"lib/widget.cpp", "lib/client.cpp"})

    def test_external_python_submodules_are_distinct_but_members_share_a_module(self):
        source = "import lib.client\nimport lib.server\nfrom util.types import A, B\n"
        _, outbound = measures.graph({"app.py": measures.imports("app.py", source)})
        self.assertEqual(outbound["app.py"], {"lib/client", "lib/server", "util/types"})

    def test_reviewed_terms_exclude_unexplained_fragments(self):
        metrics = dict(terms=[dict(term="equal", symbol="assertEqual", prior_files=1, similar=None,
                                   file="tests.py", line=1)])
        decision = dict(terms=[dict(term="review", previous="A code check.", definition="A scored risk review.")])
        self.assertIn("assertEqual", " ".join(report.terminology(metrics, decision)))
        final = " ".join(report.terminology(metrics, dict(decision, dimensions={})))
        self.assertNotIn("assertEqual", final)
        self.assertIn("A scored risk review.", final)
        self.assertIn("A code check.", final)

    def test_complexity_thresholds(self):
        for n, band in [(10, "normal"), (11, "watch"), (15, "watch"), (16, "elevated"),
                        (20, "elevated"), (21, "very high")]:
            c = Change("a.py", "a.py", "A", "")
            c.attach("head", "def handler(x):\n" + "    if x: return 1\n" * (n - 1))
            fn = measures.complexity(c)[0][0]
            self.assertEqual((fn["after"], fn["band"]), (n, band))

    def test_severity_and_detection_are_separate(self):
        issue = dict(severity="high", probability="unlikely", discoverability="easy")
        self.assertEqual(risk.residual(issue), "low")
        self.assertEqual(issue["severity"], "high")
        self.assertEqual(risk.residual(dict(issue, probability="possible", discoverability="hard")), "high")
        self.assertEqual(risk.residual(dict(issue, probability="possible")), "medium")

    def test_differentiate_widening_from_reuse(self):
        c = Change("config.ts", "config.ts", "M", "")
        c.before = "export type Currency = 'USD';\n"
        c.after = "export type Currency = 'USD' | 'EUR';\n"
        defined = list(measures.definitions([c]))
        self.assertEqual(defined[0]["term"], "Currency")
        self.assertIn("USD", defined[0]["previous"])
        self.assertNotIn("EUR", defined[0]["previous"])
        self.assertIn("EUR", defined[0]["definition"])
        c.before = c.after
        c.after += "const checkoutCurrency: Currency = 'USD';\n"
        self.assertFalse(list(measures.definitions([c])))
        self.assertEqual(measures.literal_domains('Role = Literal["staff", "guest"]'), {"Role": {"staff", "guest"}})

    def test_map_keeps_line_positions_and_pairs(self):
        edits = [(3, 0, 3, 2), (8, 3, 10, 1)]
        self.assertEqual(list(treemap.bands(edits)), [(2, 2, treemap.COLORS[0]),
                                                     (9, 1, treemap.COLORS[2]), (10, 2, treemap.COLORS[1])])

    def test_comments_and_removed_hazards(self):
        c = Change("example.js", "example.js", "M", "@@ -1 +1 @@\n-el.innerHTML = input;\n+// el.innerHTML = input;\n")
        c.before = "el.innerHTML = input;\n"
        c.after = "// el.innerHTML = input;\n"
        self.assertFalse(list(risk.hazard_matches(c)))

    def test_skip_inflections(self):
        self.assertIsNone(measures.near_match("measures", ["measured"]))
        self.assertIsNone(measures.near_match("branch", ["branches"]))
        self.assertIsNone(measures.near_match("comment", ["comments"]))
        self.assertEqual(measures.near_match("verificaton", ["verification"]), "verification")
