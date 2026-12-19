---
title: 'Explain how to change a busy listen port'
type: bugfix
ticket: '98'
created: '2026-12-19'
status: built
baseline_revision: 'ef608d3504d50c312c17c7f8cc8989a7bd46b563'
route: oneshot
route_source: auto
risk: low
review: quick
review_source: pinned
lenses_ran: [quick, adversarial]
review_loop_iteration: 0
context: ['AGENTS.md', '_bmad-output/backlog/story-fix-explain-how-to-change-a-busy-listen-port.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem** — Refs #521. A busy listen port stops local startup, but the bind error does not tell users what to change. Quick start hides the setting.

**Approach** — Show the default and the top-level port choices before startup. On address conflicts, log the effective port and how to change it, including the environment override. Preserve unsuccessful exit, discovery, defaults and all other diagnostics. No new setting or ledger migration.

</frozen-after-approval>

## Implementation Notes

One small change to the existing error path suffices. This lane reserves the Quick start and Status sections of `README.md`, the local setup in `docs/running.md` and only the startup call in `src/plotroom/app/serve.py`. Leave configuration and successful startup alone.

- Cover direct and automatic startup, failed publication, discovery and unrelated errors in `tests/test_daemon_start.py`. Check both guides in `tests/test_docs_setup.py`.
- Use the bind error preserved by Uvicorn on exit. Local autostart already reads the last structured error.
- Move the port advice out of the collapsed notes and link the running guide from Status.
- The pinned Uvicorn version raises `SystemExit` inside the bind exception handler. Check the original `OSError` for `EADDRINUSE` and re-raise the exit unchanged. No port probe or retry is needed.

## Plan Change Log

## Review Triage Log

- Medium, patched. The first test checked a fixed client against a daemon started on port zero. The replacement starts a temporary instance on an explicit port and checks both publication and local discovery.
- Adversarial checks confirmed that the override survives autostart log rotation and that a held directory lock takes precedence over a busy port. No additional findings.

## Verification

- `uv run python -m pytest tests/test_daemon_start.py tests/test_docs_setup.py` exercises the local fixtures and the visible setup instructions.
- Run Ruff, Pyright, the dependency check and the parallel test suite. Verify live startup and discovery separately after release.
