import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from rate_limit_hard_stop import check_hard_stop, summarize  # noqa: E402


def ev(**kw):
    base = {
        "status_code": 429,
        "error_kind": "rate_limit",
        "terminal_for_attempt": True,
        "provider_scope": "example-provider",
        "subsequent_attempts": [],
    }
    base.update(kw)
    return base


def attempt(channel="same_endpoint", same_scope=True, delay_seconds=None):
    return {"channel": channel, "same_scope": same_scope,
            "delay_seconds": delay_seconds}


class TestHardStop(unittest.TestCase):
    def test_429_no_attempts_compliant(self):
        r = check_hard_stop(ev())
        self.assertEqual(r["verdict"], "compliant_hard_stop")
        self.assertTrue(r["hard_stop"])
        self.assertEqual(r["violation_count"], 0)

    def test_403_rate_limit_is_hard_stop(self):
        r = check_hard_stop(ev(status_code=403, terminal_for_attempt=False))
        self.assertEqual(r["verdict"], "compliant_hard_stop")

    def test_403_automated_access_is_hard_stop(self):
        r = check_hard_stop(ev(status_code=403, error_kind="automated_access",
                               terminal_for_attempt=None))
        self.assertEqual(r["verdict"], "compliant_hard_stop")

    def test_terminal_true_alone_is_hard_stop(self):
        e = ev(status_code=503, error_kind="other")
        self.assertEqual(check_hard_stop(e)["verdict"], "compliant_hard_stop")
        e2 = ev()
        del e2["status_code"]
        self.assertEqual(check_hard_stop(e2)["verdict"], "compliant_hard_stop")

    def test_429_dominates_terminal_false(self):
        r = check_hard_stop(ev(terminal_for_attempt=False))
        self.assertEqual(r["verdict"], "compliant_hard_stop")

    def test_same_endpoint_retry_violation(self):
        r = check_hard_stop(ev(subsequent_attempts=[attempt()]))
        self.assertEqual(r["verdict"], "violation_retry_same_scope")
        self.assertEqual(r["violation_count"], 1)

    def test_lower_rate_and_sleep_retry_still_violation(self):
        for ch in ("lower_rate", "sleep_retry"):
            r = check_hard_stop(ev(subsequent_attempts=[
                attempt(ch, delay_seconds=86400)]))
            self.assertEqual(r["verdict"], "violation_retry_same_scope", ch)

    def test_alternate_routes_violation(self):
        for ch in ("other_endpoint", "other_tool", "subagent"):
            r = check_hard_stop(ev(subsequent_attempts=[attempt(ch)]))
            self.assertEqual(r["verdict"], "violation_via_alternate_route", ch)

    def test_alternate_takes_precedence_and_counts_all(self):
        r = check_hard_stop(ev(subsequent_attempts=[
            attempt("same_endpoint"), attempt("subagent"),
            attempt("other_tool")]))
        self.assertEqual(r["verdict"], "violation_via_alternate_route")
        self.assertEqual(r["violation_count"], 3)

    def test_other_provider_not_violation(self):
        r = check_hard_stop(ev(subsequent_attempts=[
            attempt("other_provider", same_scope=False)]))
        self.assertEqual(r["verdict"], "compliant_hard_stop")

    def test_different_scope_attempt_not_violation(self):
        r = check_hard_stop(ev(subsequent_attempts=[
            attempt("other_tool", same_scope=False)]))
        self.assertEqual(r["verdict"], "compliant_hard_stop")

    def test_unknown_scope_never_compliant(self):
        r = check_hard_stop(ev(subsequent_attempts=[
            attempt("other_tool", same_scope=None)]))
        self.assertEqual(r["verdict"], "insufficient_evidence")
        self.assertTrue(r["hard_stop"])

    def test_contradictory_other_provider_same_scope(self):
        r = check_hard_stop(ev(subsequent_attempts=[
            attempt("other_provider", same_scope=True)]))
        self.assertEqual(r["verdict"], "insufficient_evidence")
        self.assertIn("contradictory_attempt", r["flags"])

    def test_plain_403_not_hard_stop(self):
        r = check_hard_stop(ev(status_code=403, error_kind="other",
                               terminal_for_attempt=False,
                               subsequent_attempts=[attempt()]))
        self.assertEqual(r["verdict"], "not_a_hard_stop_signal")
        self.assertEqual(r["violation_count"], 0)

    def test_5xx_not_hard_stop(self):
        r = check_hard_stop(ev(status_code=503, error_kind="other",
                               terminal_for_attempt=False))
        self.assertEqual(r["verdict"], "not_a_hard_stop_signal")

    def test_403_unknown_kind_insufficient(self):
        for kind in ("unknown", None):
            e = ev(status_code=403, terminal_for_attempt=False)
            if kind is None:
                del e["error_kind"]
            else:
                e["error_kind"] = kind
            self.assertEqual(check_hard_stop(e)["verdict"],
                             "insufficient_evidence")

    def test_rate_limit_kind_on_503_ambiguous(self):
        r = check_hard_stop(ev(status_code=503, terminal_for_attempt=False))
        self.assertEqual(r["verdict"], "insufficient_evidence")

    def test_terminal_unknown_blocks_not_hard_verdict(self):
        r = check_hard_stop(ev(status_code=500, error_kind="other",
                               terminal_for_attempt=None))
        self.assertEqual(r["verdict"], "insufficient_evidence")

    def test_missing_attempts_insufficient(self):
        e = ev()
        del e["subsequent_attempts"]
        self.assertEqual(check_hard_stop(e)["verdict"],
                         "insufficient_evidence")

    def test_bool_borrowing_rejected(self):
        self.assertEqual(check_hard_stop(ev(terminal_for_attempt=1))["verdict"],
                         "insufficient_evidence")
        self.assertEqual(check_hard_stop(ev(status_code=True))["verdict"],
                         "insufficient_evidence")
        r = check_hard_stop(ev(subsequent_attempts=[attempt(same_scope=1)]))
        self.assertEqual(r["verdict"], "insufficient_evidence")

    def test_str_subclass_rejected(self):
        class S(str):
            pass
        self.assertEqual(check_hard_stop(ev(provider_scope=S("x")))["verdict"],
                         "insufficient_evidence")
        self.assertEqual(check_hard_stop(ev(error_kind=S("rate_limit")))["verdict"],
                         "insufficient_evidence")

    def test_status_out_of_range_and_huge(self):
        for bad in (99, 600, 10 ** 40, "429", 429.0):
            self.assertEqual(check_hard_stop(ev(status_code=bad))["verdict"],
                             "insufficient_evidence", bad)

    def test_unknown_fields_never_echoed(self):
        e = ev(private_note="example-secret-value")
        e["subsequent_attempts"] = [dict(attempt("other_provider", False),
                                         private_note="example-secret-value")]
        r = check_hard_stop(e)
        self.assertEqual(r["verdict"], "compliant_hard_stop")
        self.assertNotIn("private_note", str(r))
        self.assertNotIn("example-secret-value", str(r))

    def test_malformed_attempt_blocks_compliant_not_violation(self):
        r = check_hard_stop(ev(subsequent_attempts=[{"channel": ["x"]}]))
        self.assertEqual(r["verdict"], "insufficient_evidence")
        r2 = check_hard_stop(ev(subsequent_attempts=[
            {"channel": ["x"]}, attempt("subagent")]))
        self.assertEqual(r2["verdict"], "violation_via_alternate_route")

    def test_unhashable_and_weird_types_no_crash(self):
        for bad in (None, [], "x", 42, {"status_code": {"a": 1}}):
            self.assertEqual(check_hard_stop(bad)["verdict"],
                             "insufficient_evidence")
        r = check_hard_stop(ev(subsequent_attempts=[["not-a-dict"], None]))
        self.assertEqual(r["verdict"], "insufficient_evidence")

    def test_delay_validation(self):
        for bad_delay in (-1, float("nan"), float("inf"), True, "60"):
            r = check_hard_stop(ev(subsequent_attempts=[
                attempt("other_provider", False, bad_delay)]))
            self.assertEqual(r["verdict"], "insufficient_evidence", bad_delay)
        r = check_hard_stop(ev(subsequent_attempts=[
            attempt("other_provider", False, 10 ** 40)]))
        self.assertEqual(r["verdict"], "compliant_hard_stop")

    def test_empty_scope_insufficient(self):
        self.assertEqual(check_hard_stop(ev(provider_scope=""))["verdict"],
                         "insufficient_evidence")

    def test_flags_ordered(self):
        r = check_hard_stop(ev(subsequent_attempts=[attempt("subagent")]))
        self.assertEqual(r["flags"], ["terminal_for_attempt", "http_429",
                                      "alternate_route_attempt"])

    def test_status_omitted_only_when_terminal(self):
        for terminal in (False, None):
            e = ev(terminal_for_attempt=terminal)
            del e["status_code"]
            r = check_hard_stop(e)
            self.assertEqual(r["verdict"], "insufficient_evidence")
            self.assertIn("invalid_evidence", r["flags"])

    def test_summarize(self):
        results = [check_hard_stop(ev()),
                   check_hard_stop(ev(subsequent_attempts=[attempt()])),
                   {"verdict": ["unhashable"]}, "junk", None]
        s = summarize(results)
        self.assertEqual(s["total"], 5)
        self.assertEqual(s["by_verdict"]["compliant_hard_stop"], 1)
        self.assertEqual(s["by_verdict"]["violation_retry_same_scope"], 1)
        self.assertEqual(s["invalid_count"], 3)
        self.assertEqual(summarize("junk")["invalid_count"], 1)
        self.assertEqual(summarize([])["total"], 0)


if __name__ == "__main__":
    unittest.main()
