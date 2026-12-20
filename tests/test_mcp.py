#!/usr/bin/env python3
"""Planchet Builder tests: core logic + stdio protocol + the JV
fixture. Standard library only. Run: python3 -m unittest discover
-s tests -v  (from the repo root)."""
import base64
import hashlib
import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import planchet_builder as pb  # noqa: E402

SUBJECT = hashlib.sha256(b"operator:example-1").hexdigest()
FUTURE = (datetime.now(timezone.utc) +
          timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
PAST = "2020-01-01T00:00:00Z"
SIG = base64.b64encode(bytes(range(64))).decode("ascii")


def good_args(**over):
    args = {
        "issuer_id": "svc:example-issuer",
        "subject_hash": SUBJECT,
        "fact": "Operator was shown offer v3 and is asked to assent.",
        "terms_text": "JV membership: $0.99 for 6 months. Consent "
                      "to join is not consent to renew.",
        "terms_version": "2026-12-19-v2.1",
        "completion_rule": {
            "rule_type": "all_of_n",
            "match_set": [{"ref": "operator:example-1",
                           "role": "matcher"}],
        },
        "verification_destination":
            "https://example.org/tap/verify/claim-1",
        "expires_at": FUTURE,
    }
    args.update(over)
    return args


class TemplateTests(unittest.TestCase):
    def test_template_covers_the_nine(self):
        t = pb.get_template()
        names = [f["name"] for f in t["fields"]]
        for required in ("claim_id", "issuer_id", "issuer_signature",
                         "subject_hash", "fact", "terms_hash",
                         "completion_rule",
                         "verification_destination", "expires_at",
                         "state", "authorization", "birth_receipt"):
            self.assertIn(required, names)
        reqs = {f["name"]: f["requirement"] for f in t["fields"]}
        self.assertEqual(reqs["authority_reference"], "conditional")
        self.assertEqual(reqs["completion_instruction"],
                         "conditional")
        self.assertIn("not NOTCHED", t["endorsement"])


class BuildTests(unittest.TestCase):
    def test_happy_path_unsigned(self):
        out = pb.build_planchet(good_args())
        self.assertTrue(out["built"])
        self.assertEqual(out["signature_status"], "unsigned")
        planchet = out["planchet"]
        self.assertEqual(planchet["state"],
                         "pending_consent_verification")
        self.assertIsNone(planchet["authorization"])
        self.assertEqual(
            planchet["claim"]["terms_hash"],
            hashlib.sha256(
                planchet["claim"]["terms_text"].encode()).hexdigest())
        self.assertEqual(planchet["birth_receipt"]["status"],
                         "to_be_cut_at_issuance")
        self.assertIsNone(planchet["birth_receipt"]["leaf_hash"])
        el2 = [c for c in out["conformance_checklist"]
               if c["element"] == 2][0]
        self.assertEqual(el2["status"], "UNSIGNED")
        raw = base64.b64decode(out["bytes_to_sign"]["base64"])
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         out["bytes_to_sign"]["sha256"])

    def test_happy_path_signed(self):
        out = pb.build_planchet(good_args(issuer_signature=SIG))
        self.assertTrue(out["built"])
        self.assertEqual(out["signature_status"], "signed")
        self.assertEqual(out["planchet"]["issuer"]["signature"], SIG)

    def test_refusal_missing_completion_rule(self):
        args = good_args()
        del args["completion_rule"]
        out = pb.build_planchet(args)
        self.assertFalse(out["built"])
        self.assertTrue(any("completion_rule" in r
                            for r in out["refusals"]))
        self.assertNotIn("planchet", out)

    def test_refusal_raw_subject(self):
        out = pb.build_planchet(
            good_args(subject_hash="operator-123@example.com"))
        self.assertFalse(out["built"])
        self.assertTrue(any("REFUSED" in r for r in out["refusals"]))

    def test_refusal_expired_expiry(self):
        out = pb.build_planchet(good_args(expires_at=PAST))
        self.assertFalse(out["built"])
        self.assertTrue(any("expires_at" in r
                            for r in out["refusals"]))

    def test_refusal_malformed_rules(self):
        bad_rules = [
            {"rule_type": "k_of_n",
             "match_set": [{"ref": "a"}], "k": 3},
            {"rule_type": "all_of_n", "match_set": []},
            {"rule_type": "whatever",
             "match_set": [{"ref": "a"}]},
            {"rule_type": "designated_closer",
             "match_set": [{"ref": "a"}], "closer": "b"},
        ]
        for rule in bad_rules:
            out = pb.build_planchet(
                good_args(completion_rule=rule))
            self.assertFalse(out["built"], rule)
            self.assertTrue(
                any("completion_rule" in r for r in out["refusals"]),
                rule)

    def test_refusal_terms_hash_mismatch(self):
        out = pb.build_planchet(good_args(terms_hash="0" * 64))
        self.assertFalse(out["built"])

    def test_refusal_grant_invoked_without_reference(self):
        out = pb.build_planchet(
            good_args(invokes_standing_grant=True))
        self.assertFalse(out["built"])
        self.assertTrue(any("authority_reference" in r
                            for r in out["refusals"]))

    def test_build_with_grant_and_instruction(self):
        out = pb.build_planchet(good_args(
            issuer_signature=SIG,
            invokes_standing_grant=True,
            authority_reference={
                "grant_id": "grant-1", "grant_version": "1",
                "grant_hash": "a" * 64,
                "manifestation_pointer": "operator-settings://home"},
            operative=True,
            completion_instruction={"act": "present_at_rail_touch"}))
        self.assertTrue(out["built"])
        report = pb.validate_planchet(
            {"payload": out["planchet"]})
        self.assertTrue(report["conformant"], report)


class ValidateTests(unittest.TestCase):
    def _signed_planchet(self):
        out = pb.build_planchet(good_args(issuer_signature=SIG))
        assert out["built"]
        return out["planchet"]

    def test_built_planchet_conforms(self):
        report = pb.validate_planchet(
            {"payload": self._signed_planchet()})
        self.assertTrue(report["conformant"], report)
        self.assertEqual(report["core_passed"], "9/9")

    def test_unsigned_planchet_fails_element_2(self):
        out = pb.build_planchet(good_args())
        report = pb.validate_planchet({"payload": out["planchet"]})
        self.assertFalse(report["conformant"])
        el2 = [e for e in report["elements"] if e["element"] == 2][0]
        self.assertEqual(el2["status"], "MISSING")

    def test_each_missing_element_is_caught(self):
        base = self._signed_planchet()
        mutations = {
            1: lambda p: p.pop("claim_id"),
            2: lambda p: p["issuer"].update(signature=None),
            3: lambda p: p.pop("subject_hash"),
            4: lambda p: p["claim"].update(terms_hash=None),
            5: lambda p: p.pop("completion_rule"),
            6: lambda p: p.pop("verification_destination"),
            7: lambda p: p.pop("expires_at"),
            8: lambda p: p.pop("state"),
            9: lambda p: p.pop("birth_receipt"),
        }
        for number, mutate in mutations.items():
            payload = json.loads(json.dumps(base))
            mutate(payload)
            report = pb.validate_planchet({"payload": payload})
            self.assertFalse(report["conformant"], number)
            el = [e for e in report["elements"]
                  if e["element"] == number][0]
            self.assertIn(el["status"], ("MISSING", "INVALID"),
                          (number, el))

    def test_jv_fixture_honest_verdict(self):
        with open(os.path.join(HERE, "fixtures",
                               "jv_payload.json")) as fh:
            jv = json.load(fh)
        report = pb.validate_planchet({"payload": jv})
        self.assertFalse(report["conformant"])
        by_el = {e["element"]: e["status"]
                 for e in report["elements"]}
        # What the JV payload genuinely carries:
        self.assertEqual(by_el[1], "PASS")   # payload_id
        self.assertEqual(by_el[8], "PASS")   # membership_state
        self.assertEqual(by_el[9], "PASS")   # register_receipts[0]
        # The known gaps (audit G3/G4):
        self.assertEqual(by_el[2], "MISSING")  # signature null
        self.assertEqual(by_el[3], "MISSING")  # hash beside, not in
        self.assertEqual(by_el[4], "MISSING")  # no terms hash (G4)
        self.assertEqual(by_el[5], "MISSING")  # no rule (G3)
        self.assertEqual(by_el[6], "MISSING")  # no destination (G3)
        self.assertEqual(by_el[7], "MISSING")  # no expiry (G3)
        self.assertEqual(report["core_passed"], "3/9")


class StdioTests(unittest.TestCase):
    def _run(self, messages):
        proc = subprocess.run(
            [sys.executable,
             os.path.join(ROOT, "planchet_builder_mcp.py")],
            input="\n".join(json.dumps(m) for m in messages) + "\n",
            capture_output=True, text=True, timeout=30)
        return [json.loads(line) for line in
                proc.stdout.strip().splitlines() if line.strip()]

    def test_protocol_round_trip(self):
        out = self._run([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "get_planchet_template",
                        "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "build_planchet",
                        "arguments": good_args(
                            issuer_signature=SIG)}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "build_planchet",
                        "arguments": good_args(
                            subject_hash="raw-id-not-a-hash")}},
        ])
        self.assertEqual(out[0]["result"]["serverInfo"]["name"],
                         "planchet-builder")
        names = [t["name"] for t in out[1]["result"]["tools"]]
        self.assertEqual(names, ["get_planchet_template",
                                 "build_planchet",
                                 "validate_planchet"])
        built = out[3]["result"]["structuredContent"]
        self.assertTrue(built["built"])
        refused = out[4]["result"]["structuredContent"]
        self.assertFalse(refused["built"])


if __name__ == "__main__":
    unittest.main()
