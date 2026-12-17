---
id: 87
type: story
title: "Archive a merged lane and settle its open steps"
parent: none
covers: []
after: []
assignee: ""
refined: true
hitl: false
risk: medium
tracker_id: "499"
remote: "https://github.com/mgd43b/plotroom/issues/499"
tracker_status: in-progress
---

# Archive a merged lane and settle its open steps

## Description

A private consumer repository has about 130 old lanes for merged work. Of these, 86 could be archived, but settling them by hand takes over 200 calls. The orchestrator needs to retire obsolete steps without claiming that someone performed them.

## Requirements

1. **Settle and archive together**
   **Given** a lane with a confirmed merge and open post-merge steps
   **When** the orchestrator explicitly settles that lane with a reason and optional evidence for any subset of the open steps
   **Then** one call settles every open checklist and follow-up step and archives the lane atomically
   **And** clears its merge notices, reminders and archive proposal and releases its claims.
2. **Preserve the history**
   **Given** a mix of open, completed and moved steps
   **When** the archived lane's history is read after a restart
   **Then** each settled step identifies the step, reason, evidence if supplied and calling role, separately from completed work
   **And** previous completions and moves are unchanged and no completion notification fires.
3. **Refuse unsafe requests**
   **Given** an open PR, no confirmed merge (including no PR), an unknown or archived lane, or a caller other than the orchestrator
   **When** settlement is requested
   **Then** it is refused without changing any lane or step.
4. **Validate before writing**
   **Given** a missing or blank reason or evidence for an unknown or no longer open step
   **When** settlement is requested
   **Then** the whole request is refused without clearing items or recording any settlement.
5. **Preview one or several lanes**
   **Given** one or more lane IDs
   **When** the orchestrator requests a dry run
   **Then** each lane shows the open steps that would be settled or its refusal, without writing anything
   **And** other roles cannot preview.
6. **Retry safely**
   **Given** a successful settlement
   **When** the same request ID is retried
   **Then** the original result returns with no additional settlement or archive.
7. **Explain the choice**
   **Given** the tools guide
   **When** an operator looks up archiving or checklists
   **Then** they can preview, supply evidence and tell settlement apart from normal completion.

Verify: Use a temporary ledger with two lanes, inspect both before and after preview, settle one, replay it and compare their histories and items. Cover each refusal and the guide with regression tests.

## Boundaries

- Ordinary `lane_archive` still refuses open steps. Workers retain their existing `checklist_done` permissions.
- Only the preview spans multiple lanes. No automatic retirement, software release or live ledger changes.

## References

- parent — none
- related — _bmad-output/initiative-orchestration-control-plane/tickets/epic-briefs-and-checklists/tickets/story-checklist-steps-the-archive-refusal-and-the-archive-item.md, Requirements (Refs #97)
- docs — docs/tools.md, Coordinate the work and Keep promises

## Notes

- Decision: 2026-12-17, approved for one story, one issue and one implementation PR.
- Risk: medium, because settling the wrong steps could hide unfinished work.
