# rate-limit-hard-stop-checker

An offline, pure-function checker for one question: **after an upstream
said "hard stop", did anything retry the same provider scope anyway?**

When a provider answers 429, a rate-limit / automated-access 403, or
marks a failure terminal for the attempt, retrying through another
endpoint, another tool, a delegated subagent, a lower rate, or after a
sleep is how accounts get locked or banned. This checker audits the
evidence after the fact -- it makes no requests of its own.

## What it does

`check_hard_stop(evidence)` takes evidence fields only (no I/O, no
network, no clock) and returns a verdict:

| Field | Values |
|---|---|
| `status_code` | exact int 100-599 (omittable only when terminal) |
| `error_kind` | `rate_limit` \| `automated_access` \| `other` \| `unknown` |
| `terminal_for_attempt` | `True` \| `False` \| `None` (unknown) |
| `provider_scope` | non-empty string label, e.g. `example-provider` |
| `subsequent_attempts` | list of `{channel, same_scope, delay_seconds}` |
| attempt `channel` | `same_endpoint` \| `other_endpoint` \| `other_tool` \| `subagent` \| `lower_rate` \| `sleep_retry` \| `other_provider` |
| attempt `same_scope` | `True` \| `False` \| `None` (unknown) |

Verdicts:

1. `insufficient_evidence` -- key evidence missing/malformed, an
   ambiguous signal (403 with unknown kind, rate-limit kind on a
   non-403/429 status, unknown terminal flag on an otherwise ordinary
   error), or a hard stop followed by an attempt whose scope is
   unknown/malformed. Missing evidence never yields "compliant".
2. `violation_via_alternate_route` -- hard stop, then a same-scope
   attempt via `other_endpoint`, `other_tool`, or `subagent`.
3. `violation_retry_same_scope` -- hard stop, then a same-scope
   `same_endpoint`, `lower_rate`, or `sleep_retry` attempt. Delay
   never excuses it.
4. `not_a_hard_stop_signal` -- an ordinary error (plain 403, 5xx,
   other kind, `terminal_for_attempt` explicitly `False`). Ordinary
   errors are never mislabelled as hard stops.
5. `compliant_hard_stop` -- a hard stop with no same-scope subsequent
   attempt. Switching to a genuinely different provider
   (`same_scope` is `False`) is compliant.

Iron rules: 429 is always a hard stop; 403 with `rate_limit` or
`automated_access` is a hard stop; `terminal_for_attempt=True` is a
hard stop whatever the status. Booleans must be real booleans (`0`/`1`
rejected), strings must be exact `str`, and unknown evidence fields
are ignored and never echoed back. The result also carries ordered
`flags`, machine-readable `reasons`, `hard_stop`
(`True`/`False`/`None`), and `violation_count`. `summarize(results)`
counts verdicts and tolerates malformed entries.

## How this differs from neighbours

Rate-limit documentation checkers audit whether a provider *documents*
its quotas and `Retry-After` behaviour; live rate-limit probers fire
requests to discover a cap; cooldown trackers schedule when a lane may
be used again. None of those answer the after-the-fact compliance
question this checker answers: given a hard-stop response and the list
of what was tried next, was the stop obeyed -- including through
alternate routes that look like "not a retry"?

## Usage

```python
import sys
sys.path.insert(0, "src")
from rate_limit_hard_stop import check_hard_stop

result = check_hard_stop({
    "status_code": 429,                      # example
    "error_kind": "rate_limit",              # example
    "terminal_for_attempt": True,            # example
    "provider_scope": "example-provider",    # example
    "subsequent_attempts": [
        {"channel": "subagent", "same_scope": True,
         "delay_seconds": 60},               # example
    ],
})
# result["verdict"] == "violation_via_alternate_route"
```

## Tests

30 unit tests (standard library `unittest`), including adversarial
cases: bool borrowing (`0`/`1`), string subclasses, unhashable and
huge values, unknown-field echo, contradictory attempts, and
NaN/infinite delays.

```bash
python3 -m unittest discover -s tests
```

## License

MIT. This is a shell/template implementation of the evidence model;
wire it to your own logs. It only judges evidence you supply -- it
does not contact any provider.
