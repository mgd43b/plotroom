# Tracker write-list for two drafts found while fixing #470 and #344

Status: DRAFT. Not published: the human publishes on a typed go-ahead.

Source: the lane that fixed #470 (and confirmed #344 was already fixed by #346), on main `d2e69aa689f8f896f7dc0c639c151a81bde14922`. Backlog 81 was seen on PR #480. Backlog 82 is the tool text that #475 left behind; its fix rides in the same pull request.

| Entry | Type | Title | Parent | Blocked by | Labels |
|---|---|---|---|---|---|
| Backlog 81 | bug | [The Merge gate fails when Kody skips a PR whose files are all ignored](../../backlog/bug-the-merge-gate-fails-when-kody-skips-a-pr-whose-files-are-all-ignored.md) | None | None | `bug`, `backlog`, `risk:medium`, `P3` |
| Backlog 82 | bug | [The ci_log tool description promises an omission line that a log kept from its tail does not have](../../backlog/bug-the-ci-log-tool-description-promises-an-omission-line-tail-only-logs-do-not-have.md) | None | None | `bug`, `backlog`, `risk:low`, `P3` |

Backlog 81 needs the human's choice of what may pass an all-ignored PR before it is built (its Notes list the options). Backlog 82 is already fixed by the pull request that adds this list.
