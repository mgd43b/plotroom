---
title: 'Declare shared workers in the Helm chart'
type: bugfix
ticket: '85'
created: '2026-12-11'
status: built
baseline_revision: 'a5fe860cda283ac30e024237bef07ed3dcb69198'
route: oneshot
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context: ['AGENTS.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Backlog 85 (#489). The Helm chart renders `[projects.X.workers.Y]` only for a bridge project, with a
required relay address, and has no value for `shared = true`. An operator of a chart-installed daemon must edit the
ConfigMap by hand to share a worker's token between lane sessions, and the next `helm upgrade` overwrites the edit.

**Approach:** Add a top-level `sharedWorkers` value: lists of worker names keyed by declared project, with or without
the bridge. Render one table per worker, with its relay address, `shared = true`, or both. Refuse an undeclared
project, a worker name the daemon refuses, a duplicate and a wrong type when the chart renders. Values that work today
render the same text.

</frozen-after-approval>

## Implementation Notes

Oneshot: about 25 lines in the template, values and schema, plus tests and docs.

- `deploy/helm/templates/config.yaml`: the worker tables move out of the bridge section and range over the sorted
  union of the project's bridge and shared workers. Go templates already ranged over bridge workers in sorted order.
- `deploy/helm/values.schema.json`: worker names use the grammar of `_WORKER` in `src/plotroom/core/roles.py`. A test
  holds the two together. Bridge worker names are not validated more strictly than before.
- A list, not a map of booleans: it has no second way to say "not shared" and no quoted-boolean mistake.
- The rendered manifests of eleven value sets were compared with main's chart, byte for byte: identical, so an
  upgrade with unchanged values restarts nothing.
- `deploy/helm/bridge_smoke.py`, which CI runs on kind, now installs with a worker that is bridged and shared and one
  that is only shared, and asks the server's own `load_config` which workers are shared.
- Kind check, on a disposable cluster that was then deleted: installed main's chart, upgraded to this one with the
  same values (the pod was not replaced, and no worker was shared), then with `sharedWorkers` for a bridge project and
  a project without the bridge (the pod was replaced, and the daemon had `agent` shared in both), then with an
  unrelated change (still shared). A session of `agent` that reported another branch was refused a claim on its one
  lane, as a shared worker's session must be; a session of a worker not declared shared was not.

## Review Triage Log

Quick lens, pass 1: 3 low. The lens ran in a fresh subagent.
- low, patch: `keys` refused a list under `bridge.projects.<project>.workers`, which `range` used to accept, and a
  `false` there no longer failed. The template ranges over the value again; both forms now match main's chart.
- low, patch: the bad-input tests pinned the wording of one Helm version's schema validator, and the CI job that runs
  them does not pin Helm. They now match the setting's name and the kind of problem.
- low, patch: `docs/running.md` did not say that the bridge smoke helper checks shared workers.

After these patches the kind check was not repeated by hand; the rendered text is the same, and CI's `helm` job runs
the smoke on kind.

## Verification

**Commands:**
- `uv run pytest tests/test_helm_chart_guards.py tests/test_helm_project_secrets.py tests/test_chart_release.py -q` -- expected: pass
- `helm lint deploy/helm --set tokenJob.enabled=true` -- expected: no failure
- `uv run --locked python -m deploy.helm.bridge_smoke` on a disposable kind cluster, as in `docs/running.md` -- expected: pass
