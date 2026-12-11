---
title: 'Report the checkout to a hosted daemon named in --url, and use --token-id with it'
type: feature
ticket: '83'
created: '2026-12-11'
status: in-review
baseline_revision: 'c2699241c2579ed682956c2f076f9e9e7904acaa'
route: oneshot
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [adversarial]
review_loop_iteration: 0
followup_review_recommended: false
context: ['AGENTS.md', '_bmad-output/backlog/story-a-client-can-report-its-checkout-to-a-hosted-daemon-it-trusts.md', 'docs/running.md']
warnings: []
deferred: []
---

<intent-contract>

## Intent

**Problem:** Against a hosted daemon the stdio proxy reports no directory or checkout, so every session of a shared
worker with several lanes is read-only, and `--token-id` is refused with `--url`, so a client needs a wrapper script.

**Approach:** `--report-checkout` on `connect`, `watch` and `gate` trusts the HTTPS endpoint in `--url` with the report a
local daemon gets. `--token-id` with `--url` finds the bearer by ID in the client's token file. Only command-line flags
count, never `PLOTROOM_URL` or `PLOTROOM_TOKEN_ID`. No server change.

</intent-contract>

## Implementation Notes

- Oneshot: one flag, one lookup and their refusals. The risk is high because of what a mistake would disclose, not because of size.
- Making the flag depend on an explicit `--url` leaves no URL comparison to get wrong.
- `--url ""` (an unset shell variable) falls back to `PLOTROOM_URL` in `connect`, so it does not count as naming an endpoint.
- The tests run real proxies against a real daemon over TLS on a name that is not loopback; only the name lookup is replaced.

## Review Triage Log

Pass 1 (adversarial, one independent reviewer, by experiment and mutation): 8 findings. high 0, medium 3, low 5, false 0.
It found no way to send a report or a stored bearer to an endpoint not named in `--url`.

| # | Finding | Verdict | Route | Evidence / action |
|---|---|---|---|---|
| 1 | An inherited `PLOTROOM_TOKEN_ID` sends a stored bearer to any `--url` | medium | patch | Both flags must be on the command line; test. |
| 2 | `gate --token-id ID --url ""` starts a local daemon and prints its verdict | medium | patch | An empty URL means the running local daemon only; test. |
| 3 | The redirect test used an injected client, so `follow_redirects=True` in the shipped one passed | medium | patch | A real proxy over TLS against a 307; the option is explicit. |
| 4 | A bound token cannot use `watch` or `gate` through a hosted endpoint | low | patch | Both pass `--report-checkout` on; test. |
| 5 | No test that the client's log is free of paths | low | patch | The proxies' stderr is captured and checked. |
| 6 | The refusal of one ID with two bearers is untested | low | patch | Test. |
| 7 | The disclosure list omits a directory named with `session_worktree` | low | patch | Docs. |
| 8 | `--report-checkout` without a credential reports nothing, silently | low | no change | As with a local daemon; the docs say "each call with a credential", and a test pins it. |

Each new guard was removed or inverted in turn, and a test failed each time.

## Verification

**Commands:**
- `uv run pytest tests/test_hosted_checkout.py tests/test_proxy.py tests/test_cli_gate.py tests/test_tokens.py tests/test_token_binding.py tests/test_lane_sessions.py tests/test_session_checkout.py` -- expected: all pass
- `uv run pytest -n auto --dist worksteal` -- expected: all pass

**Live check on kind (2026-12-11): 17 of 17 passed.** The image was built from this branch and served by the Helm chart, with
nginx ending TLS in the cluster under a test CA, reached at a private network address and not over loopback. The chart cannot
declare a `shared` worker, so the check added one to the installed ConfigMap.

| Opt-in | Result |
|---|---|
| off | no directory or checkout header in the 14 requests nginx logged; both sessions read-only; a bound token refused |
| on | each session wrote to its own lane and was refused for the other; both were offered `session_worktree` |
| on, bound token through `gate` | worked from inside the binding, refused from outside |
| on, `http` URL | refused to start |
| on, untrusted certificate | no request reached the endpoint |
| on, daemon's log | no reported path, branch or bearer |

`pr_ci` and `ci_log` need GitHub data the kind fixture does not have; `tests/test_hosted_checkout.py` covers them over TLS.
