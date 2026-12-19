---
id: 97
type: story
title: "Reference an external decision log from decide and ask"
parent: epic-decision-log
covers: [R1]
after: ["100.89", "100.90"]
refined: false
hitl: true
risk: high
---

# Reference an external decision log from decide and ask

## Description

decide stores exact_words and checks the configured human, author and projected GitHub comment body. ask checks text against an issue comment and records options and time for stale and buried checks. Search indexes those local words. A chat citation still requires text.

Add project-scoped entry locators and distinguish them from verified words. Matt must choose the policy in Notes before implementation.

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
   **Given** references are off or supplemental links are selected
   **When** existing decide and ask calls are replayed
   **Then** full-copy behavior stays the default. Keep byte-exact words, configured human and projected author checks, comment text matching, options, settlement and search behavior. Under the supplemental policy a link never replaces required text.
4. **Reject unsafe references** (R1)
   **Given** an invalid ID, traversal, missing template, origin override, foreign project or unauthorized writer
   **When** either tool attempts to record a reference
   **Then** refuse atomically without fetching content, leaking a location or bypassing GitHub citation checks.

Verify: Resolve path and URL entries in a temporary project and compare the ledger, search and ask state with full-copy mode.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare a full-copy decision, projected ask and search hit and verify the old citation refusals.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. C6 and the spine's Human words convention require verbatim records. Reference-only storage needs an explicit exception. Preserve AD-8 writer checks and C15 search visibility for both variants.
- Ledger migration — yes. Store references in a distinct variant so reference-only rows need no fabricated text or comment IDs. Keep existing rows and search backfill readable as full copies.
- Ship one feature PR with tests, a short section in docs/ and the README status update. Include a migration note and test backup and upgrade of an existing ledger.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-decision-log/epic-decision-log.md, Requirements R1
- guide — docs/tools.md, Keep your word, exactly
- goals — docs/features.md, Operator goals and Local search

## Notes

- Decision: 2026-12-19, proposed lane order. Take the shared files and current migration head after 96 lands.

- Unknown: C6, R18, R19, R28, AD-6, AD-8 and the Human words convention. A locator alone cannot satisfy the verbatim decision rule or prove GitHub comment history. Approve a distinct reference-only record for both tools with no implied approval (recommended), or keep verified copies and add supplemental links only.
- Risk: high. A pointer could be mistaken for verified human approval.
- Extra check: Change a template and inspect old references, search backfill and goal results for silent reinterpretation.
