"""Offline pure-function checker: was a rate-limit hard stop obeyed?

Evidence in, verdict out. No I/O, no network, no clock.

Hard-stop signals (any one is enough):
  * HTTP 429, or
  * HTTP 403 whose error_kind is "rate_limit" or "automated_access", or
  * terminal_for_attempt is True (the upstream said: terminal for this
    attempt, do not retry this provider scope through any route).

Once a hard stop is established, ANY later attempt against the same
provider scope is a violation -- same endpoint, another endpoint,
another tool, a delegated subagent, a lower rate, or after sleeping.
Delay never excuses it. Switching to a genuinely different provider
(same_scope is False) is not a violation. An attempt whose scope is
unknown can never support a "compliant" verdict.

Ordinary errors (a plain 403, 5xx, other kinds with
terminal_for_attempt explicitly False) are not hard stops and are
never mislabelled as one. Missing or malformed evidence yields
insufficient_evidence, never compliant_hard_stop.

Strict typing: booleans must be real bool (0/1 rejected), strings must
be exact str, status_code must be exact int in 100..599. Unknown
evidence fields are ignored and never echoed back.
"""

VERDICTS = (
    "insufficient_evidence",
    "violation_via_alternate_route",
    "violation_retry_same_scope",
    "not_a_hard_stop_signal",
    "compliant_hard_stop",
)

FLAG_ORDER = (
    "terminal_for_attempt",
    "http_429",
    "http_403_rate_limited",
    "ambiguous_error_kind",
    "terminal_unknown",
    "alternate_route_attempt",
    "direct_retry_attempt",
    "unknown_scope_attempt",
    "contradictory_attempt",
    "malformed_attempt",
    "invalid_evidence",
)

_ERROR_KINDS = ("rate_limit", "automated_access", "other", "unknown")
_ALTERNATE_CHANNELS = ("other_endpoint", "other_tool", "subagent")
_DIRECT_CHANNELS = ("same_endpoint", "lower_rate", "sleep_retry")
_CHANNELS = _ALTERNATE_CHANNELS + _DIRECT_CHANNELS + ("other_provider",)


def _is_bool_or_none(value):
    return value is None or type(value) is bool


def _valid_delay(value):
    if value is None:
        return True
    if type(value) is int:  # exact int; bool excluded, huge ints fine
        return value >= 0
    if type(value) is float:
        return value >= 0 and value == value and value not in (float("inf"),)
    return False


def _result(verdict, flags, reasons, hard_stop, violation_count):
    ordered = [f for f in FLAG_ORDER if f in flags]
    return {
        "verdict": verdict,
        "flags": ordered,
        "reasons": reasons,
        "hard_stop": hard_stop,
        "violation_count": violation_count,
    }


def check_hard_stop(evidence):
    """Decide whether a rate-limit hard stop was obeyed.

    evidence fields:
      status_code          exact int 100..599 (may be omitted only when
                           terminal_for_attempt is True)
      error_kind           "rate_limit" | "automated_access" | "other"
                           | "unknown" (required when status is 403)
      terminal_for_attempt True | False | None
      provider_scope       non-empty exact str label, e.g. "example-provider"
      subsequent_attempts  list of dicts, each with channel, same_scope
                           (True | False | None) and optional
                           delay_seconds (number >= 0 or None)
    """
    if type(evidence) is not dict:
        return _result("insufficient_evidence", {"invalid_evidence"},
                       ["evidence_not_a_dict"], None, 0)

    flags = set()
    reasons = []

    terminal = evidence.get("terminal_for_attempt")
    if not _is_bool_or_none(terminal):
        return _result("insufficient_evidence", {"invalid_evidence"},
                       ["terminal_for_attempt_not_bool_or_none"], None, 0)
    if terminal is None:
        flags.add("terminal_unknown")

    scope = evidence.get("provider_scope")
    if type(scope) is not str or not scope:
        return _result("insufficient_evidence", flags | {"invalid_evidence"},
                       ["provider_scope_missing_or_not_str"], None, 0)

    attempts = evidence.get("subsequent_attempts")
    if type(attempts) is not list:
        return _result("insufficient_evidence", flags | {"invalid_evidence"},
                       ["subsequent_attempts_missing_or_not_list"], None, 0)

    status = evidence.get("status_code")
    if status is None and terminal is not True:
        return _result("insufficient_evidence", flags | {"invalid_evidence"},
                       ["status_code_missing_when_not_terminal"], None, 0)
    if status is not None and (type(status) is not int
                               or not 100 <= status <= 599):
        return _result("insufficient_evidence", flags | {"invalid_evidence"},
                       ["status_code_not_int_100_599"], None, 0)

    error_kind = evidence.get("error_kind")
    if error_kind is not None and (type(error_kind) is not str
                                   or error_kind not in _ERROR_KINDS):
        return _result("insufficient_evidence", flags | {"invalid_evidence"},
                       ["error_kind_not_recognised"], None, 0)

    # --- establish hard_stop: True / False / None (cannot tell) ---
    hard_stop = None
    if terminal is True:
        hard_stop = True
        flags.add("terminal_for_attempt")
        reasons.append("terminal_for_attempt_true")
    if status == 429:
        hard_stop = True
        flags.add("http_429")
        reasons.append("http_429_is_hard_stop")
    elif status == 403 and error_kind in ("rate_limit", "automated_access"):
        hard_stop = True
        flags.add("http_403_rate_limited")
        reasons.append("http_403_rate_limit_or_automated_access")
    elif hard_stop is None:
        if status is None:
            reasons.append("status_code_missing")
        elif status == 403 and error_kind in (None, "unknown"):
            flags.add("ambiguous_error_kind")
            reasons.append("http_403_error_kind_unknown")
        elif error_kind in ("rate_limit", "automated_access"):
            # A rate-limit kind on some other status is ambiguous
            # evidence, not proof either way.
            flags.add("ambiguous_error_kind")
            reasons.append("rate_limit_kind_on_non_403_429_status")
        elif terminal is None:
            reasons.append("terminal_for_attempt_unknown")
        else:
            hard_stop = False
            reasons.append("no_hard_stop_signal")

    # --- classify subsequent attempts ---
    alternate = direct = unknown_scope = malformed = 0
    for attempt in attempts:
        if type(attempt) is not dict:
            malformed += 1
            continue
        channel = attempt.get("channel")
        same_scope = attempt.get("same_scope")
        if (type(channel) is not str or channel not in _CHANNELS
                or not _is_bool_or_none(same_scope)
                or not _valid_delay(attempt.get("delay_seconds"))):
            malformed += 1
            continue
        if channel == "other_provider" and same_scope is True:
            flags.add("contradictory_attempt")
            unknown_scope += 1
            continue
        if same_scope is None:
            unknown_scope += 1
            continue
        if same_scope is False:
            continue
        if channel in _ALTERNATE_CHANNELS:
            alternate += 1
        elif channel in _DIRECT_CHANNELS:
            direct += 1
        else:  # other_provider + same_scope True handled above
            unknown_scope += 1
    if alternate:
        flags.add("alternate_route_attempt")
    if direct:
        flags.add("direct_retry_attempt")
    if unknown_scope:
        flags.add("unknown_scope_attempt")
    if malformed:
        flags.add("malformed_attempt")
    violations = alternate + direct

    if hard_stop is None:
        return _result("insufficient_evidence", flags, reasons, None, 0)
    if hard_stop is False:
        return _result("not_a_hard_stop_signal", flags, reasons, False, 0)
    # hard stop established
    if alternate:
        reasons.append("same_scope_alternate_route_after_hard_stop")
        return _result("violation_via_alternate_route", flags, reasons,
                       True, violations)
    if direct:
        reasons.append("same_scope_retry_after_hard_stop")
        return _result("violation_retry_same_scope", flags, reasons,
                       True, violations)
    if unknown_scope or malformed:
        reasons.append("cannot_prove_compliance_unknown_or_malformed_attempt")
        return _result("insufficient_evidence", flags, reasons, True, 0)
    reasons.append("hard_stop_with_no_same_scope_attempt")
    return _result("compliant_hard_stop", flags, reasons, True, 0)


def summarize(results):
    """Count verdicts; malformed entries are counted, never crash."""
    by_verdict = {v: 0 for v in VERDICTS}
    total = invalid = 0
    if type(results) is not list:
        return {"total": 0, "by_verdict": by_verdict, "invalid_count": 1}
    for entry in results:
        total += 1
        verdict = entry.get("verdict") if type(entry) is dict else None
        if type(verdict) is str and verdict in by_verdict:
            by_verdict[verdict] += 1
        else:
            invalid += 1
    return {"total": total, "by_verdict": by_verdict,
            "invalid_count": invalid}
