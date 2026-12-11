---
id: 85
type: bug
title: "The Helm chart cannot declare a shared worker"
parent: none
covers: []
after: []
assignee: ""
refined: true
hitl: false
risk: medium
severity: P2
tracker_id: "489"
remote: "https://github.com/mgd43b/plotroom/issues/489"
tracker_status: backlog
---

# The Helm chart cannot declare a shared worker

## Description

The docs tell an operator to declare a worker `shared` when several lane sessions use its token, because the daemon otherwise cannot tell a shared token from a lane's own. The Helm chart renders the daemon's configuration and has no value for this. It can render a worker only for a project that uses the Switchboard bridge, and then only with the worker's relay address. An operator of a chart-installed daemon must edit the ConfigMap by hand, and the next `helm upgrade` overwrites the edit. A chart value should declare a project's shared workers, with or without the bridge.

## Reproduction

1. Follow "Share one worker token between lane sessions" in `docs/running.md` for a daemon installed with the chart.
2. Look for a chart value that renders `shared = true` under `[projects.<project>.workers.<worker>]`.

Actual: none exists. `bridge.projects.<project>.workers` maps a worker name to a relay address only, needs a `board`, and renders no `shared` key.

Expected: a chart value declares the workers, the rendered configuration holds `shared = true` for each, and the daemon treats them as shared after every upgrade.

Seen while checking #484 on kind, from the chart at `3a3c956`.

## Cause Hypothesis

The chart's configuration template writes worker tables only inside its bridge section, each with a required relay address. The `shared` setting came later (#375), and the chart was not extended.

## Acceptance Criteria

1. **A value declares shared workers without the bridge**
   **Given** a project with no bridge settings
   **When** the chart renders with a worker of that project declared shared
   **Then** the configuration declares the worker with `shared = true`, and the daemon loads it as shared.
2. **A worker can be bridged and shared**
   **Given** a bridge project
   **When** the same worker has a relay address and is declared shared
   **Then** the configuration holds one table for the worker, with both settings, and the daemon loads it
   **And** a shared worker of a bridge project that has no relay address renders with `shared = true` only.
3. **Values that work today render the same configuration**
   **Given** values that use none of the new setting
   **When** the chart renders
   **Then** the configuration is the same text as before.
4. **Bad input fails when the chart renders**
   **Given** a project that is not in `projects`, a worker name the daemon refuses, a name listed twice, or a value of the wrong type
   **When** `helm template`, `helm install` or `helm upgrade` runs
   **Then** it fails with a message that names the setting and what is wrong with it.
5. **Docs**
   **Given** `docs/running.md`
   **When** an operator reads the chart section or the shared worker section
   **Then** it shows the chart value, with and without the bridge.
6. **Tests cover the condition found and fixed**
   **Given** the test suite and the chart checks CI runs on kind
   **When** they run
   **Then** they cover criteria 1 to 4
   **And** a chart installed on a disposable kind cluster with the value starts a daemon that has the worker shared.
7. **Or: no change is needed, with proof**
   **Given** the reproduction
   **When** it is run on the current chart
   **Then** the expected behavior already holds, with the evidence recorded in Notes; this supersedes 1 to 6

## Boundaries

- Must not change: what `bridge.projects` means, or which of its values the chart accepts.
- Out: other daemon settings the chart does not render, and publishing the chart.

## References

- parent — none
- docs — docs/running.md, sections "Share one worker token between lane sessions" and "Run the Helm chart in local kind"
- related — https://github.com/mgd43b/plotroom/issues/375, the `shared` worker setting
- related — https://github.com/mgd43b/plotroom/issues/484, lane sessions of a shared worker against a hosted daemon
- related — https://github.com/mgd43b/plotroom/issues/11, the Helm chart epic

## Notes

- Decision: 2026-12-11, filed and built on mgd43b's go-ahead: "Yes, file and fix both". A private consumer repository is moving its sessions to a chart-installed daemon with a shared worker.
- Code locations, for the builder: `deploy/helm/templates/config.yaml`; `_shared_workers` in `src/plotroom/app/config.py` reads the setting; `_WORKER` in `src/plotroom/core/roles.py` is the grammar of a worker name.
- Risk: medium, because a wrong render stops a daemon that starts today.
- Severity: P2. A hand edit of the ConfigMap works until the next upgrade.
