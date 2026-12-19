---
id: 98
type: story
title: "fix: Explain how to change a busy listen port"
parent: none
covers: []
after: []
refined: true
hitl: false
risk: low
tracker_id: "521"
remote: "https://github.com/mgd43b/plotroom/issues/521"
tracker_status: backlog
---

# fix: Explain how to change a busy listen port

## Description

The default is 8765. Top-level port, port = 0 and the `PLOTROOM_PORT` override already work. The README hides the setting in a collapsed section and a listener bind failure lacks Plotroom-specific guidance.

Surface it during setup and on address-in-use errors.

## Requirements

1. **Explain a collision**
   **Given** a held test port configured as the effective listen port
   **When** serve fails with address already in use
   **Then** exit unsuccessfully and name the occupied port, the top-level port setting and how to choose another value or 0. Mention PLOTROOM_PORT when it takes precedence. Make the cause visible through local autostart too.
2. **Keep discovery intact**
   **Given** a free explicit port or port = 0
   **When** a temporary instance starts
   **Then** clients discover the actual port. Never silently switch ports on conflict or advertise a failed listener. A data-directory lock or unrelated bind error retains its own diagnostic.
3. **Show it before startup**
   **Given** a reader following Quick start
   **When** they reach the first serve command
   **Then** the default, top-level example and port-zero behavior are visible without expanding details and agree with docs/running.md.

Verify: Start with a held test port and then port zero, and check the guide and client discovery.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with optional features off. Compare normal startup and local client discovery on the unchanged port.

## Boundaries

- A small github.com setup keeps its existing defaults. All optional features default to off. This diagnostic fix changes failure text and documentation only. No change to 8765, successful startup or port selection.
- Ledger migration — no. No new state or configuration key.
- Ship one fix PR with tests, a short section in docs/running.md and a README Quick start and status update.

## References

- setup — docs/running.md, Run your own local instance
- guide — README.md, Quick start
- testing — CONTRIBUTING.md, How CI runs the tests

## Notes

- Decision: 2026-12-19, approved lane order. Independent lane. Reserve the README, running guide and server startup files before editing.

- Risk: low. An unclear error delays setup.
