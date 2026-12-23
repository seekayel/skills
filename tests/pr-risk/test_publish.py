"""Publishing tests never contact GitHub."""

import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/pr-risk/scripts"))

import publish
import risk
import scoring

ARTIFACT = "https://github.com/example/repo/actions/runs/1/artifacts/234"
BOT = {"type": "Bot", "login": "github-actions[bot]"}
HEAD = "a" * 40


def fixture():
    metrics = dict(head=HEAD, base="b" * 40, worktree=False, history_days=90, shallow=False,
                   files=[], terms=[], tests=[], pipelines=[],
                   diffusion=dict(files=0, lines=0, directories=0, subsystems=0, entropy=0))
    dimensions = {k: dict(score=5, reason="Reported risk.", remediation="Try the affected path.")
                  for k in scoring.QUESTIONS}
    vote = dict(dimensions=dimensions, risks=[], terms=[], summary="Example. @anyone <script> ![image](uri)")
    review = dict(orchestrator="astra", reviewers=dict(astra=dict(model="gpt-6.3-astra", status="reviewed")),
                  reviews=dict(astra=vote))
    decision = risk.decide(metrics, dict(vote, overall=5, mitigations=["Test the server."]))
    return dict(metrics=metrics, assessment=decision, review=review)


class Publication(unittest.TestCase):
    def test_creates_one_comment_with_table_and_clean_artifact_link(self):
        fake = [dict(id=10, user=dict(login="someone", type="User"), body=publish.MARKER + "\nspoofed"),
                dict(id=11, user=BOT, body="another workflow")]
        with patch.object(publish, "github", side_effect=[fake, {"head": {"sha": HEAD}}, {}]) as github:
            publish.publish(37, fixture(), ARTIFACT)
        method, path, data = github.call_args.args
        self.assertEqual((method, path), ("POST", "issues/37/comments"))
        body = data["body"]
        self.assertTrue(body.startswith(publish.MARKER + "\n"))
        for present in ("**medium** · 5/10", "Top mitigations", "Test the server.", ARTIFACT, HEAD,
                        "Astra · evidence", "| Discoverability |", "| 5/10 |"):
            self.assertIn(present, body)
        for absent in ("@anyone", "![image]", "<script>", "](treemap.svg)"):
            self.assertNotIn(absent, body)

    def test_updates_own_comment_after_pagination(self):
        pages = [[dict(user=None, body=None)] * 100, [dict(id=45, user=BOT, body=publish.MARKER + "\nold")]]
        with patch.object(publish, "github", side_effect=[*pages, {"head": {"sha": HEAD}}, {}]) as github:
            publish.publish(3, fixture(), ARTIFACT)
        self.assertIn("page=2", github.call_args_list[1].args[1])
        self.assertEqual(github.call_args.args[:2], ("PATCH", "issues/comments/45"))

    def test_changed_head_and_read_only_are_never_written(self):
        with patch.object(publish, "github", side_effect=[[], {"head": {"sha": "changed"}}]) as github, \
                patch("builtins.print"):
            publish.publish(3, fixture(), ARTIFACT)
            self.assertTrue(all(c.args[0] == "GET" for c in github.call_args_list))
        with patch.dict(os.environ, {"READ_ONLY_PR": "true"}, clear=True), \
                patch.object(publish, "github") as github, patch("builtins.print"):
            publish.main()
            github.assert_not_called()
        worktree = fixture()
        worktree["metrics"]["worktree"] = True
        with self.assertRaises(ValueError):
            publish.comment(worktree)

    def test_retargeted_pr_with_same_head_is_never_written(self):
        live = {"head": {"sha": HEAD}, "base": {"ref": "release"}}
        with patch.object(publish, "github", side_effect=[[], live]) as github, patch("builtins.print"):
            publish.publish(3, fixture(), ARTIFACT, base_ref="main")
        self.assertTrue(all(c.args[0] == "GET" for c in github.call_args_list))

    def test_oversized_reports_retain_the_table_and_actions(self):
        payload = fixture()
        payload["review"]["reviews"] = {f"model{n}": payload["review"]["reviews"]["astra"] for n in range(6)}
        for row in payload["review"]["reviews"]["model0"]["dimensions"].values():
            row["reason"] = "@" * 500
            row["remediation"] = "#" * 500
        body = publish.comment(payload, ARTIFACT)
        self.assertLessEqual(len(body.encode()), publish.MAX_BYTES)
        self.assertIn("Individual justifications are in the full report", body)
        self.assertIn("Test the server.", body)
        self.assertIn("Overall", body)
        self.assertIn(ARTIFACT, body)

    def test_api_transport_and_permission_error_hide_token_and_response(self):
        env = dict(GITHUB_REPOSITORY="example/repo", GH_TOKEN="sensitive", PR_NUMBER="3", ARTIFACT_URL=ARTIFACT)
        with patch.dict(os.environ, env, clear=True), patch("urllib.request.build_opener") as transport:
            transport.return_value.open.return_value = io.BytesIO(b"{}")
            publish.github("POST", "issues/3/comments", {"body": "risk"})
            request = transport.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, "https://api.github.com/repos/example/repo/issues/3/comments")
            self.assertEqual(request.get_header("Authorization"), "Bearer sensitive")
            self.assertEqual(json.loads(request.data), {"body": "risk"})
            self.assertIs(transport.call_args.args[0], publish.NoRedirect)
            self.assertIsNone(publish.NoRedirect().redirect_request(request, None, 302, '', {}, 'other'))
            transport.return_value.open.side_effect = HTTPError("mock", 403, "sensitive", {}, None)
            with patch("sys.argv", ["publish.py", "mock"]), patch.object(Path, "read_text", return_value="{}"), \
                    patch.object(publish, "comment", return_value="body"), patch("builtins.print") as log:
                publish.main()
            self.assertIn("::warning::", log.call_args.args[0])
            self.assertNotIn("sensitive", str(log.call_args))
