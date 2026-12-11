---
id: 81
type: bug
title: "The Merge gate fails when Kody skips a PR whose files are all ignored"
parent: none
covers: []
after: []
assignee: ""
refined: false
hitl: false
risk: medium
severity: P3
---

# The Merge gate fails when Kody skips a PR whose files are all ignored

## Description

Kody does not review a pull request whose changed files all match its "Ignored files" patterns. It posts a `Kody Code Review` check run that is `COMPLETED` with conclusion `skipped`, titled "Code Review Skipped", with a summary that starts "All Files Ignored" and names the ignored files. Rule 1 of the Merge gate (`docs/auto-merge.md`) needs a `success` or `neutral` Kody run on some commit, so the gate refuses the PR. No later Kody run can change that while every file stays ignored. The PR can merge only after someone adds a file that Kody reviews, or merges around the gate.

## Reproduction

Seen on PR #480 (the Helm chart 0.8.0 target), on its first head `f1a509dbbff8b5e78e393f867533e797cbd0f29b`, which changed only `deploy/chart_release_target.json`:

1. Kody's check run 149709444731 completed `skipped`: "Code Review Skipped", "All Files Ignored — Check your 'Ignored files' patterns in settings (Ignored: deploy/chart_release_target.json)".
2. The Merge gate job 149712199112 failed with: no 'Kody Code Review' run finished with success or neutral on any commit of this PR (seen: f1a509d app=None COMPLETED/SKIPPED).
3. The PR passed only after a second commit, `ba19ebb7c0a9317194ef1196cb8de796abbf33c5`, added `docs/releasing.md`, which Kody reviewed.

Expected: a PR whose whole diff Kody ignores by configuration is not blocked forever for lack of a review Kody will never give.

## Cause Hypothesis

Rule 1 treats every skipped Kody run alike. A skip because all files are ignored is a final answer from Kody, not a review still to come. The gate cannot read Kody's ignore patterns: they live in Kody's settings, and the Actions token cannot read them.

## Acceptance Criteria

1. **An all-ignored PR is not blocked forever**
   **Given** a PR whose final diff is only files Kody ignores, and Kody's skipped run on its head
   **When** the Merge gate runs
   **Then** it passes the PR by a rule that says why, or refuses it with a reason that names what a person must do; whichever the decision in Notes chooses
2. **The gate stays closed for everything else**
   **Given** a skipped Kody run for any other reason, a skipped run on an older head, a run from another app, or a PR whose final diff holds a file the skip did not name
   **When** the Merge gate runs
   **Then** rule 1 refuses it as it does today
3. **Tests cover the condition found and fixed**
   **Given** the test suite
   **When** it runs
   **Then** a test with PR #480's check-run payload fails on the defect and passes on the fix, and tests cover 2
4. **The rule is documented**
   **Given** `docs/auto-merge.md`
   **When** a reader looks up rule 1
   **Then** it describes the all-ignored case

## References

- parent — none
- The gate — scripts/merge_gate.py, rule 1; docs/auto-merge.md, "The rule"
- The example — https://github.com/mgd43b/plotroom/pull/480

## Notes

- Open question for the human (hitl when refined): what may pass an all-ignored PR. (a) Accept the skipped run when its summary's ignored list covers every file in the final diff, which trusts Kody's free text, though only from a run the gate already trusts by name. (b) Keep a copy of the ignore patterns in the repository for the gate to match, which can drift from Kody's settings. (c) Keep refusing, but print a reason that says Kody ignores every file and how to get a review (add a reviewed file, or change the patterns).
- Kody's ignore list is the human's setting. Whether `deploy/chart_release_target.json` should stay ignored is part of the same decision.
- Risk: medium, because it loosens what the merge gate accepts.
