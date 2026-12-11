---
id: 82
type: bug
title: "The ci_log tool description promises an omission line that a log kept from its tail does not have"
parent: none
covers: []
after: [80]
assignee: ""
refined: false
hitl: false
risk: low
severity: P3
---

# The ci_log tool description promises an omission line that a log kept from its tail does not have

## Description

Backlog 80 (#475) corrected `docs/tools.md`: a log kept from its tail alone has no `##[plotroom]` line, and only `truncated` and `bytes` show that its head is gone. The `ci_log` MCP tool's own description, which agents read instead of the docs, still says that such a line "marks what is missing" for any long log.

## Reproduction

On main `d2e69aa689f8f896f7dc0c639c151a81bde14922`:

1. Read the `ci_log` tool description (`src/plotroom/adapters/mcp/server.py`, the `ci_log` docstring).

Actual: "A long log is kept from its end and from its first failure; a line such as "##[plotroom]lines 9-118 of the job log are not kept" marks what is missing".

Expected: it says, as `docs/tools.md` does, that the line marks lines left out between kept parts, and that a log kept from its end alone has no such line.

## Cause Hypothesis

The fix for #475 changed `docs/tools.md` and not the tool text.

## Acceptance Criteria

1. **The tool text matches the keeper**
   **Given** the `ci_log` tool description
   **When** an agent reads it
   **Then** it says a log kept from its end alone has no omission line, and that `truncated` and `bytes` show its head is gone

## References

- parent — none
- Related — backlog 80, https://github.com/mgd43b/plotroom/issues/475
- Tool guide — docs/tools.md, "How much of a job log is kept"

## Notes

- Fixed in the same pull request that drafts this entry (the fix for #470 and #344): a docstring change of a few lines, with no behavior change. Publish it as done-when-merged, or close it with that PR's evidence.
- Risk: low, because text only.
