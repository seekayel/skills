"""No paid requests. Test real request construction and parsing with a stub transport."""

import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/pr-risk/scripts"))

import report
import review
from changes import Change

VALID = json.dumps({"summary": "A small edit.", "risks": [], "terms": []})
PACKET = {"patches": [{"file": "a.py", "diff": "+pass"}], "patch_truncated": False}
KEYS = {env: name + "-fake-token" for name, (_, env) in review.MODELS.items() if env}


class Reviewers(unittest.TestCase):
    def setUp(self):
        self.change = Change("a.py", "a.py", "A", "")
        self.change.attach("head", "pass\n")
        self.changes = {"a.py": self.change}

    def test_all_wire_formats_and_preferred_synthesis(self):
        calls = []
        keys = dict(KEYS, META_API_KEY="fake-meta-key")

        def send(request, timeout):
            body, url = json.loads(request.data), request.full_url
            self.assertGreater(timeout, 0)
            self.assertNotIn("fake-token", url + str(body))
            self.assertNotIn("fake-meta-key", url + str(body))
            self.assertNotIn("tools", body)
            if "googleapis.com" in url:
                self.assertIn("gemini-4-neon:generateContent", url)
                self.assertEqual(request.get_header("X-goog-api-key"), keys["GEMINI_API_KEY"])
                user = body["contents"][0]["parts"][0]["text"]
                reply = {"candidates": [{"content": {"parts": [{"thought": True, "text": "not output"},
                                                               {"text": VALID}]}}]}
                model = "gemini-4-neon"
            elif "anthropic.com" in url:
                self.assertEqual(request.get_header("X-api-key"), keys["ANTHROPIC_API_KEY"])
                self.assertIsNotNone(request.get_header("Anthropic-version"))
                model, user = body["model"], body["messages"][0]["content"]
                reply = {"content": [{"type": "thinking"}, {"type": "text", "text": VALID}]}
            else:
                model, user = body["model"], body["input"][-1]["content"]
                provider = {"gpt-6.3-astra": ("OPENAI_API_KEY", "openai.com"),
                            "grok-4.7": ("XAI_API_KEY", "x.ai"),
                            "muse-wonder-1.0": ("META_API_KEY", "meta.ai")}[model]
                self.assertEqual(url, "https://api." + provider[1] + "/v1/responses")
                self.assertEqual(request.get_header("Authorization"), "Bearer " + keys[provider[0]])
                self.assertFalse(body["store"])
                reply = {"output": [{"type": "reasoning"}, {"type": "message", "content": [
                    {"type": "output_text", "text": VALID}]}]}
            calls.append((model, json.loads(user)))
            return io.BytesIO(json.dumps(reply).encode())

        with patch.dict(os.environ, keys, clear=True), patch("urllib.request.build_opener") as transport:
            transport.return_value.open.side_effect = send
            opinion, info = review.review_ci(PACKET, self.changes, "wonder-api")
        self.assertEqual(opinion, json.loads(VALID))
        self.assertEqual(info["orchestrator"], "astra")
        self.assertEqual(len(calls), 7)
        self.assertEqual(len({m for m, _ in calls[:-1]}), 6)
        self.assertTrue(all("reviews" not in payload for _, payload in calls[:-1]))
        self.assertEqual(calls[-1][0], "gpt-6.3-astra")
        self.assertEqual(len(calls[-1][1]["reviews"]), 6)

    def test_orchestration_order_on_failure(self):
        sequence = []

        def respond(name, model, key, instructions, data):
            if "reviews" in json.loads(data):
                sequence.append(name)
                if name == "astra":
                    raise TimeoutError("do not print credentials")
                if name == "neon":
                    return "malformed"
            return VALID

        with patch.dict(os.environ, KEYS, clear=True), patch.object(review, "request_review", respond):
            opinion, info = review.review_ci(PACKET, self.changes)
        self.assertEqual(sequence, ["astra", "neon", "opus"])
        self.assertEqual(info["orchestrator"], "opus")
        self.assertEqual(opinion, json.loads(VALID))
        self.assertNotIn("credentials", json.dumps(info))

    def test_unavailable_providers_and_no_quiet_muse_substitution(self):
        with patch.dict(os.environ, {"META_API_KEY": "fake"}, clear=True), patch.object(review, "request_review") as api:
            opinion, details = review.review_ci(PACKET, self.changes)
        api.assert_not_called()
        self.assertIsNone(opinion)
        self.assertEqual(details["orchestrator"], "static")
        self.assertEqual(details["reviewers"]["muse"]["model"], "muse-wonder-full-1.0")
        with patch.dict(os.environ, KEYS, clear=True), patch.object(review, "request_review") as api:
            review.review_ci(dict(PACKET, patches=[]), self.changes)
        api.assert_not_called()

    def test_muse_code_runner_gets_no_api_keys_or_checkout(self):
        with patch.dict(os.environ, {"META_API_KEY": "private", "PATH": "/bin", "HOME": "/home/fixture"}, clear=True), \
                patch("shutil.which", return_value="/bin/muse"), patch("subprocess.run") as cli:
            cli.return_value.stdout = VALID.encode()
            opinion, details = review.review_ci(PACKET, self.changes, "wonder-full")
        self.assertIn("muse-wonder-full-1.0", cli.call_args.args[0])
        self.assertNotIn("META_API_KEY", cli.call_args.kwargs["env"])
        self.assertFalse(Path(cli.call_args.kwargs["cwd"]).exists())
        self.assertEqual(details["orchestrator"], "combined without synthesis")
        self.assertIsNotNone(opinion)

    def test_invalid_or_failed_review_is_never_an_approval(self):
        def respond(name, *args):
            if name == "astra":
                raise HTTPError("https://provider.invalid", 403, "private error body", {}, None)
            if name == "neon":
                return json.dumps({"summary": "All clear", "risks": [{"file": "other.py", "line": 7}], "terms": []})
            return "null"

        with patch.dict(os.environ, KEYS, clear=True), patch.object(review, "request_review", respond):
            opinion, details = review.review_ci(PACKET, self.changes)
        self.assertIsNone(opinion)
        self.assertEqual(details["reviewers"]["astra"]["status"], "HTTP 403")
        self.assertEqual(details["reviewers"]["neon"]["status"], "invalid response")
        self.assertNotIn("private", json.dumps(details))

    def test_one_key_one_call(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}, clear=True), \
                patch.object(review, "request_review", return_value=VALID) as request:
            _, details = review.review_ci(PACKET, self.changes)
        self.assertEqual(details["orchestrator"], "neon")
        self.assertEqual(request.call_count, 1)

    def test_unsynthesized_findings_keep_the_stronger_credible_concern(self):
        shared = dict(file="a.py", line=1, kind="Regression", discoverability="hard", probability="possible")
        reviews = {s: dict(risks=[dict(shared, severity=s)], terms=[]) for s in ("low", "high")}
        result = review.combine(reviews)
        self.assertEqual(len(result["risks"]), 1)
        self.assertEqual(result["risks"][0]["severity"], "high")

    def test_untrusted_outputs(self):
        self.assertNotIn("<img", report.plain("\n<img onerror='bad'>"))
        self.assertNotIn("![", report.plain("![image](https://invalid)"))
        self.assertNotIn("\n", report.code("\n## spoofed"))
        for line in (0, False, 2):
            with self.assertRaises(ValueError):
                review.validated(json.dumps({"summary": "Okay", "terms": [],
                    "risks": [{"file": "a.py", "line": line}]}), self.changes)
