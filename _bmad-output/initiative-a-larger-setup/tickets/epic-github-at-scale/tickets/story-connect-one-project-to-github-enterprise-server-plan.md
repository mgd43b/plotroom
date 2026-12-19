---
title: Connect one project to GitHub Enterprise Server
type: feature
ticket: 89
created: '2026-12-19'
status: built
baseline_revision: 'ef608d3504d50c312c17c7f8cc8989a7bd46b563'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: [AGENTS.md, _bmad-output/initiative-a-larger-setup/tickets/epic-github-at-scale/tickets/story-connect-one-project-to-github-enterprise-server.md]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

Enable repository reads on one explicitly trusted GitHub Enterprise Server per project. An arbitrary API override could expose a bearer token or signed App request. Derive REST, GraphQL and web destinations from one HTTPS origin and bind project history to it.

## Boundaries & Constraints

Keep the existing projection, single writer, App owner and permission checks, rate controls and merge rules. Preserve github.com defaults and local PAT fixtures. No live writes, new secret stores, schema changes, release or scale work.

## I/O & Edge-Case Matrix

| Scenario | Input | Result | Failure handling |
|---|---|---|---|
| Trusted project | `ghes_origin = "https://ghes.example.com"` | REST /api/v3, GraphQL /api/graphql, web at root | No fallback |
| Unsafe configuration | HTTP, user info, paths, conflicting bases | Refuse before use | Safe configuration error |
| Untrusted response | Redirect, foreign pagination or download, arbitrary check link | Never forward credentials | Reject unsafe evidence, ignore details links |
| Missing capability | Unsupported version, endpoint or field | Identify host, versions and operation | Separate access and rate failures, refuse incomplete evidence |
| Restart | Changed host or port, including legacy history | Require fresh project | Restore original setting to recover |

</frozen-after-approval>

## Code Map

- `src/plotroom/app/config.py` validates projects in _github_projects. `app/serve.py` opens each SQLite ledger before starting credentials, webhooks and polling.
- `adapters/github/__init__.py` owns list pagination and repository clients. `read.py` serves details and ticket trees, including two GraphQL operations. `app_credential.py` separately pins installation URLs.
- `adapters/github/junit.py` and `job_logs.py` use a separate unauthenticated download transport. `ci.py` projects run links. `core/merge_controller.py` builds clerk guidance using GatePolicy.
- `tests/test_merge_controller_e2e.py` and `tests/test_github_details.py` provide repository doubles. Reuse mounted key and resolver fixtures.

## Tasks & Acceptance

- [x] Add failing tests in `tests/test_github_ghes*.py` for all six story criteria and trace both credential types.
- [x] Validate and derive destinations in `app/config.py` and `adapters/github/`. Wire them in `app/serve.py` and guard REST pages, signed requests, web links and downloads.
- [x] Bind origins using the existing event log before starting inputs in `app/serve.py`. Treat unbound GitHub history as github.com, including cursor-only ledgers.
- [x] Report capabilities in memory through the GitHub reader and project diagnostics. Keep the gate conservative. Qualify clerk guidance in `core/merge_controller.py`.
- [x] Update `README.md`, `docs/features.md`, credential guidance and story status.

### Acceptance criteria

1. Given the HTTPS double, when polling and reading tickets, then all pages, threads, merge records, App calls, links and guidance use their intended bases.
2. Given environment, file and reference PATs and an App, when exercising the story's tool suite, then the repository facts agree. Given identical installations on two hosts, when refreshing or rejecting credentials, then minting and caching stay isolated.
3. Given unsafe matrix inputs, when configuring or reading, then no credentials reach other destinations, downloads, diagnostics or storage.
4. Given supported and incomplete servers, when connecting, then versions or unknown values and specific failures are visible and incomplete evidence cannot pass.
5. Given a populated project, when switching and restoring origins, then refusal precedes credentials and restored history remains usable.
6. Given no new option, when connecting to github.com or loopback, then existing behavior remains, including loopback App refusal.

## Implementation Notes

The daemon validates the origin before initializing repository inputs and records it with a system event. A SQLite lookup detects old ledgers even when their only GitHub state is a cursor. No Alembic revision is needed.

The shared enterprise reader reports versions and operation failures in the snapshot. The CI and issue readers check links before projection, and the clerk command qualifies the repository. Additional tests caught and now cover decoded parent paths leaving the REST base and comment citations pointing outside the project.

## Plan Change Log

## Review Triage Log

Two high and six medium findings, all patched.

| Verdict | Route | Evidence and correction |
|---|---|---|
| High | Patch | A direct reader constructor accepted an arbitrary base. Check the allowlist during construction as well as configuration loading. |
| Medium | Patch | Parent path segments could escape the REST base. Reject literal and escaped parent paths before sending. |
| Medium | Patch | An issue URL could reference a different origin. Check the full reference before accepting a comment or issue relationship. |
| High | Patch | The configured fixture address was used as the origin of an unbound ledger. Treat prior GitHub state as github.com and bind new fixtures before using credentials. |
| Medium | Patch | HTTPX rejects invalid numeric IP addresses after the event would have been stored. Validate before startup. |
| Medium | Patch | A success on a different deployment or PR could remove a failure. Separate operation and resource identities in memory. |
| Medium | Patch | The thread decoder requires nested connection and node fields. Report missing fields before projection. |
| Medium | Patch | An App 403 with a secondary rate limit in its body overwrote the correct category with an authentication failure. Use the bounded payload classification. |

## Verification

- `uv run python -m pytest tests/test_github_ghes*.py` for the trace and negative cases.
- `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run pyright`, `uv run python tests/depcheck.py` and `uv run python -m pytest -n 4 --dist worksteal` must pass.
- Review adversarially before opening the PR. After release the verification lane compares a live small github.com setup with the option absent.


All 77 GHES cases passed, including the four credential traces. The local Python 3.14 suite passed 3,619 tests before integration with the parallel port change. Ruff, formatting, Pyright and the dependency check passed. No review findings were deferred.
