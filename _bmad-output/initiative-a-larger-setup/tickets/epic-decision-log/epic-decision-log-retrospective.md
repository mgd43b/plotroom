---
epic: epic-decision-log
date: 2026-12-19
verdict: accepted-with-open-items
criteria: declared
headless: true
---

# External decision log references retrospective

## Epic summary

[Epic 106](epic-decision-log.md) · [#511](https://github.com/mgd43b/plotroom/issues/511) · 0.11.0 at `22c3348`

| Story | Build record | Merged PR | Plan range | Release witness |
|---|---|---|---|---|
| [106.97](tickets/story-reference-an-external-decision-log-from-decide-and-ask.md) | [Plan](tickets/story-reference-an-external-decision-log-from-decide-and-ask-plan.md) | [#532](https://github.com/mgd43b/plotroom/pull/532) | `feb0c41..8a0045c` | [#520](https://github.com/mgd43b/plotroom/issues/520#issuecomment-7875857535) |

At intake every listed plan was `built` and every story was in `review`. No tickets were pending.
Ranges start at the recorded baseline and end at the next baseline or the inferred final merge.
Use each PR's first-parent diff to separate concurrent work. No separate run folders or session
logs were available, so this review draws no conclusions about session behavior.

## Findings

- **R1 · accept the separation of records.** `core/decision_log.py` (163 lines) validates a
  closed reference object and derives a locator without fetching it. Revision 0039 adds
  `decision_log_refs`. `test_decision_log.py:65–156` exercises two projects, path and URL
  patterns, opt-out, unsafe references and replay after a template change.
- **R1 · accept compatibility.** `test_decision_log.py:157–252` checks missing ask metadata,
  private search backfill, author and word checks, refusal of mixed settlement and settlement
  by a full decision. `test_decision_log_transport.py` checks that a reference cannot
  satisfy a decision goal. `test_migrations.py:1573` starts from a populated ledger with
  full copies and a pending ask. The tests exercise upgraded storage and citation refusals
  in separate scenarios.
- **Scale edge · defer D1.** `Ledger.list_decisions` and `Ledger.list_asks` append references
  after copies. `decision_log_sql.py` selects the full matching set and reads all unsettled
  reference asks for processing. The MCP lists in `adapters/mcp/server.py:1408–1418,1508–1517`
  have no page argument. Test mixed-history size and ordering before expanding adoption.

## Behavior verification

On a temporary project with a URL pattern, `ask` and `decide` both returned
`verified=false` for the same entry ID. One ask remained in the list after that decision.
The focused cases also exercised HTTP and stdio, including raw input validation.

The #520 release witness records full copies with `decision_log` absent. It does not
individually report a search hit and each citation refusal. Those results come from
fixtures. No live external log was read.

The [verification record](../write-list-2026-12-19-retrospective-candidates.md#verification-record) gives the shared fixture scope,
release comparison and limits of the live evidence.

## Previous-retro follow-through

At `22c3348`, the preceding epic (`epic-remote-jobs`) had no retrospective on main.
There were no earlier action items to verify. This batch proposes all seven sets together.

## Action items

- [D1](../write-list-2026-12-19-retrospective-candidates.md#d1) — Human queue maintainer to measure mixed-history reads and bound list and tick work.
- [V2](../write-list-2026-12-19-retrospective-candidates.md#v2) — Verification lane to compare reference and full-copy behavior with authorized synthetic entries.

## Decision records

The story 97 plan and `112ba1c` preserve full-copy verification and treat references as a different record type. The approved requirement already distinguishes the two. No separate decision record proposed.

## Acceptance verdict

**accepted-with-open-items** against the declared criteria. Both tools resolve project-scoped references without conferring approval. Upgrade, private search, pending asks and full-copy refusals have fixture evidence. Large mixed histories remain unmeasured.

## Open questions

What page order should a caller see when full copies and references are interleaved?

## Assumptions

The headless run used the explicit folder `-H tickets/epic-decision-log` under the initiative for #511.
The machine verdict is `accepted-with-open-items`. There was no human override.
The release witness covers compatibility with the options absent. Enabled checks used fixtures only.
Scope approval is pending for D1, V2. No decision record was written.
