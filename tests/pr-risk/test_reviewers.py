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
import risk
import scoring
from changes import Change

def vote(value=3):
    return dict(summary="A small edit.", risks=[], terms=[],
                dimensions={key: dict(score=value, reason="One line in a.py.", remediation=f"Check {key}.")
                            for key in scoring.QUESTIONS})


VALID = json.dumps(vote())
FINAL = json.dumps(dict(vote(), overall=4, mitigations=["Exercise the affected path."]))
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
            if "reviews" in json.loads(user):
                reply["output"][1]["content"][0]["text"] = FINAL
            calls.append((model, json.loads(user)))
            return io.BytesIO(json.dumps(reply).encode())

        with patch.dict(os.environ, keys, clear=True), patch("urllib.request.build_opener") as transport:
            transport.return_value.open.side_effect = send
            opinion, info = review.review_ci(PACKET, self.changes, "wonder-api")
        self.assertEqual(opinion, json.loads(FINAL))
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
                return FINAL
            return VALID

        with patch.dict(os.environ, KEYS, clear=True), patch.object(review, "request_review", respond):
            opinion, info = review.review_ci(PACKET, self.changes)
        self.assertEqual(sequence, ["astra", "neon", "opus"])
        self.assertEqual(info["orchestrator"], "opus")
        self.assertEqual(info["failed"], ["astra synthesis", "neon synthesis"])
        self.assertEqual(opinion, json.loads(FINAL))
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

    def test_no_subscription_muse_automation_in_ci(self):
        with patch.dict(os.environ, {"META_API_KEY": "private"}, clear=True), patch("subprocess.run") as cli:
            opinion, details = review.review_ci(PACKET, self.changes)
        cli.assert_not_called()
        self.assertIn("local Muse Code", details["reviewers"]["muse"]["status"])
        self.assertIsNone(opinion)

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
        self.assertIn("neon review", details["failed"])
        self.assertNotIn("private", json.dumps(details))

    def test_one_reviewer_still_gets_separate_adjudication(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test"}, clear=True), \
                patch.object(review, "request_review", side_effect=[VALID, FINAL]) as request:
            _, details = review.review_ci(PACKET, self.changes)
        self.assertEqual(details["orchestrator"], "neon")
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[0].args[3], scoring.INSTRUCTIONS)
        self.assertEqual(request.call_args_list[1].args[3], scoring.SYNTHESIS)

    def test_unsynthesized_findings_keep_the_stronger_credible_concern(self):
        shared = dict(file="a.py", line=1, kind="Regression", discoverability="hard", probability="possible")
        reviews = {s: dict(vote(), risks=[dict(shared, severity=s)]) for s in ("low", "high")}
        result = review.combine(reviews)
        self.assertEqual(len(result["risks"]), 1)
        self.assertEqual(result["risks"][0]["severity"], "high")

    def test_untrusted_outputs(self):
        self.assertNotIn("<img", report.plain("\n<img onerror='bad'>"))
        self.assertNotIn("![", report.plain("![image](https://invalid)"))
        self.assertNotIn("bad.example", report.plain("Visit https://bad.example or www.bad.example"))
        self.assertNotIn("\n", report.code("\n## spoofed"))
        for line in (0, False, 2):
            with self.assertRaises(ValueError):
                scoring.validated(json.dumps(dict(vote(), risks=[{"file": "a.py", "line": line}])), self.changes)

    def test_provisional_does_not_bury_a_late_high_risk(self):
        base = dict(file="a.py", line=1, discoverability="hard", probability="possible", check="Verify the backup.")
        first = dict(vote(), risks=[dict(base, kind=f"minor {i}", severity="low") for i in range(6)])
        last = dict(vote(), risks=[dict(base, kind="Data loss", severity="high")])
        for reviews in ({"a": first, "b": last}, {"b": last, "a": first}):
            combined = review.combine(reviews)
            self.assertEqual(combined["risks"][0]["kind"], "Data loss")
            metrics = dict(files=[], terms=[], diffusion=dict(lines=1, files=1))
            self.assertEqual(risk.decide(metrics, combined)["mitigations"][0], "Verify the backup.")

    def test_blind_challenges_only_for_extremes_and_only_on_contested_dimensions(self):
        calls = []

        def respond(name, model, key, instructions, data):
            args = json.loads(data)
            calls.append((name, args))
            if "reviews" in args:
                self.assertEqual(instructions, scoring.SYNTHESIS)
                self.assertEqual(args["unresolved"], ["severity"])
                self.assertEqual(args["reviews"]["astra"]["dimensions"]["severity"]["score"], 6)
                return FINAL
            if "prior" in args:
                self.assertNotIn("reviews", args)
                self.assertNotIn("challenges", args)
                self.assertEqual(list(args["questions"]), ["severity"])
                self.assertIn(name, ("astra", "opus"))
                self.assertEqual(args["prior"]["severity"]["reason"], name)
                if name == "opus":
                    raise TimeoutError()
                return json.dumps(dict(dimensions={"severity": vote(6)["dimensions"]["severity"]}))
            self.assertEqual(args, PACKET)
            first = vote()
            first["dimensions"]["severity"].update(score={"astra": 10, "neon": 5, "opus": 2, "fable": 5}[name],
                                                  reason=name)
            return json.dumps(first)

        keys = {k: v for k, v in KEYS.items() if k != "XAI_API_KEY"}
        with patch.dict(os.environ, keys, clear=True), patch.object(review, "request_review", respond):
            opinion, info = review.review_ci(PACKET, self.changes)
        self.assertEqual(len(calls), 7)
        self.assertEqual(info["challenges"]["astra"]["initial"]["severity"]["score"], 10)
        self.assertEqual(info["challenges"]["opus"]["status"], "unavailable or timed out")
        self.assertEqual(info["reviews"]["opus"]["dimensions"]["severity"]["score"], 2)
        self.assertEqual(opinion["overall"], 4)
        explanation = "\n".join(report.reviewers(info))
        self.assertIn("severity 10 → 6", explanation)
        self.assertIn("remains on severity", explanation)

    def test_challenge_boundary_and_invalid_recheck(self):
        self.assertFalse(scoring.challenges(dict(x=vote(2), y=vote(5))))
        self.assertEqual(len(scoring.challenges(dict(x=vote(2), y=vote(6)))), 2)
        with self.assertRaises(ValueError):
            scoring.ratings(vote(), ["coupling"])

    def test_no_preferred_orchestrator_is_explicit_and_keeps_ratings(self):
        with patch.dict(os.environ, {"XAI_API_KEY": "demo"}, clear=True), \
                patch.object(review, "request_review", return_value=VALID) as request:
            opinion, info = review.review_ci(PACKET, self.changes)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(info["orchestrator"], "provisional")
        self.assertNotIn("overall", opinion)
        self.assertEqual(opinion["dimensions"], vote()["dimensions"])

    def test_scores_must_be_complete_justified_integers(self):
        for bad in (-1, 11, 4.0, True, "4", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                scoring.validated(json.dumps(vote(bad)), self.changes)
        for key in ("reason", "remediation"):
            invalid = vote()
            invalid["dimensions"]["churn"][key] = "   "
            with self.assertRaises(ValueError):
                scoring.validated(json.dumps(invalid), self.changes)
        partial = vote()
        partial["dimensions"].pop("entropy")
        with self.assertRaises(ValueError):
            scoring.validated(json.dumps(partial), self.changes)
        for bad in ([], [" "], ["one", "One"], list("abcdef")):
            with self.assertRaises(ValueError):
                scoring.validated(json.dumps(dict(vote(), overall=4, mitigations=bad)), self.changes, True)
        with self.assertRaises(ValueError):
            scoring.validated(VALID, self.changes, True)

    def test_overall_comes_from_adjudication_even_when_structural_signals_are_high(self):
        metrics = dict(files=[dict(path="x", excluded=True)], terms=[],
                       diffusion=dict(lines=500, files=8, subsystems=2, entropy=.8))
        for value, label in enumerate(["trivial"] * 2 + ["low"] * 3 + ["medium"] * 3 + ["high"] * 3):
            final = risk.decide(metrics, dict(vote(value), overall=value, mitigations=["Test it."]))
            self.assertEqual(final["grade"], label)
            self.assertEqual({d["grade"] for d in final["dimensions"].values()}, {label})
            self.assertNotIn("floor", final)
