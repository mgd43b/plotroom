---
id: 97
type: story
title: "Reference an external decision log from decide and ask"
parent: epic-decision-log
covers: [R1]
after: ["100.89", "100.90"]
refined: true
hitl: false
risk: high
tracker_id: "520"
remote: "https://github.com/mgd43b/plotroom/issues/520"
tracker_status: review
status: built
---

# Reference an external decision log from decide and ask

## Description

decide stores exact_words and checks the configured human, author and projected GitHub comment body. ask checks text against an issue comment and records options and time for stale and buried checks. Search indexes those local words. A chat citation still requires text.

Add distinct project-scoped reference-only records that never imply approval or verified words.

## Requirements

1. **Resolve external entries** (R1)
   **Given** an opted-in project with a configured path or HTTPS URL pattern and a valid entry ID
   **When** the orchestrator records and reads a decision and an ask
   **Then** each reference resolves to the expected project location without accessing a file or URL. Retain entry identity and record provenance. Preserve the recorded destination across template changes.
2. **Avoid a second copy** (R1)
   **Given** the approved reference-only mode is enabled
   **When** a decision or ask refers to an external entry
   **Then** the reference variant stores no copied body, paraphrase or invented quote in events, ledger or search. Return only authorized metadata and a locator. For a pointer without an issue comment, mark burial and issue closure checks unavailable. Evaluate age and options only from explicit metadata and report missing inputs. Preserve any pending ask through search backfill. A pointer alone cannot settle an ask, satisfy a decision goal or prove approval.
3. **Keep verified copies** (R1)
   **Given** a caller uses the default full-copy form, with or without references enabled
   **When** existing decide and ask calls are replayed
   **Then** full-copy behavior stays the default. Keep byte-exact words, configured human and projected author checks, comment text matching, options, settlement and search behavior.
4. **Reject unsafe references** (R1)
   **Given** an invalid ID, traversal, missing template, origin override, foreign project or unauthorized writer
   **When** either tool attempts to record a reference
   **Then** refuse atomically without fetching content, leaking a location or bypassing GitHub citation checks.

Verify: Resolve path and URL entries in a temporary project and compare the ledger, search and ask state with full-copy mode.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare a full-copy decision, projected ask and search hit and verify the old citation refusals.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. C6 and the spine's Human words convention require verbatim records. The approved locator variant contains no human words and can never serve as verified testimony or approval. Preserve AD-8 writer checks and C15 search visibility for both variants.
- Ledger migration — yes. Store references in a distinct variant so reference-only rows need no fabricated text or comment IDs. Keep existing rows and search backfill readable as full copies.
- Ship one feature PR with tests, a short section in docs/ and the README status update. Include a migration note and test backup and upgrade of an existing ledger.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-decision-log/epic-decision-log.md, Requirements R1
- guide — docs/tools.md, Keep your word, exactly
- goals — docs/features.md, Operator goals and Local search

## Notes

- Decision: 2026-12-19, approved lane order. Take the shared files and current migration head after 96 lands.

- Decision: On 2026-12-19, the coordinator asked “Approve the list with all six recommended options?” Matt answered “Yes, all recommended”. Add a distinct reference-only record to decide and ask. It implies no approval and never counts as verified words. Full copies retain verbatim checks (C6, R18, R19, R28, AD-6, AD-8, Human words).
- Risk: high. A pointer could be mistaken for verified human approval.
- Extra check: Change a template and inspect old references, search backfill and goal results for silent reinterpretation.
