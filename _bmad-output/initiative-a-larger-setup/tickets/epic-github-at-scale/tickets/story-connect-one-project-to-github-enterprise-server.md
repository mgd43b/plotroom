---
id: 89
type: story
title: "Connect one project to GitHub Enterprise Server"
parent: epic-github-at-scale
covers: [R1]
after: []
refined: true
hitl: false
risk: high
tracker_id: "512"
remote: "https://github.com/mgd43b/plotroom/issues/512"
tracker_status: review
status: built
---

# Connect one project to GitHub Enterprise Server

## Description

Project validation permits only api.github.com and local HTTP test fixtures for PATs. App credentials separately pin the installation API so a configured URL cannot redirect signed requests. The reader appends /graphql to the REST base and pins API versions. That gives the wrong GraphQL path on GHES.

Require REST, GraphQL and web URLs to share one explicitly trusted HTTPS GHES origin. Bind credentials to that host and check its capabilities.

## Requirements

1. **Separate the three bases** (R1)
   **Given** a project explicitly trusting ghes.example.com
   **When** the custom HTTPS double serves REST under /api/v3, GraphQL under /api/graphql and web pages at the configured web base
   **Then** each read including pagination, review threads, merge records and installation calls reaches its own endpoint and generated links and clerk guidance target the right host. No operation falls back to github.com.
2. **Exercise both credentials** (R1)
   **Given** a PAT from the environment, token_file or token_ref, then an App with its existing mounted key and installation ID
   **When** the suite runs merge_gate, prs, pr_ci, ci_log, lane_ready, checklist_done, goal_set, goal, brief, ask, decide and GitHub-backed ticket reads against the double
   **Then** each returns the expected repository facts including logs and checklists. App issuance verifies the owner, requests only the configured repository and read permissions, caches in memory per project and host, and renews on expiry or rejection.
3. **Keep secrets on the trusted origin** (R1)
   **Given** HTTP outside the existing loopback fixture, userinfo, a mismatched origin or port, a cross-host redirect, pagination link or download
   **When** configuration or a request tries to use it
   **Then** unsafe bases are rejected before credential use. No PAT, signed App request or installation token reaches an unconfigured destination or a web or artifact download. Keep signed download validation separate. Logs, errors and ledgers contain no credentials.
4. **Diagnose capability gaps** (R1)
   **Given** a supported host, an unsupported API version, an unavailable endpoint or GraphQL field, or a refused credential
   **When** the project first connects
   **Then** report the detected host and API versions or explicitly unknown values, the affected operation and missing capability separately from authentication or rate failures. Incomplete evidence cannot pass the gate.
5. **Keep histories separate** (R1)
   **Given** an existing GitHub project ledger
   **When** a restart changes its host while keeping the same repository name
   **Then** require a fresh project before reading credentials or reusing cursors, webhook bindings, tokens or projected records. Changing the configuration back recovers the original project.
6. **Preserve defaults** (R1)
   **Given** an existing github.com project or loopback PAT fixture
   **When** no enterprise setting is present
   **Then** the same URLs and checks apply, including refusal of App credentials on loopback.

Verify: Run all GitHub tools against custom HTTPS paths with both credentials and inspect every destination.

**Verified when** the fixture tests pass in CI and, after release, the verification lane records the version and a before-and-after check on a live small github.com setup with the feature off. Compare GitHub availability, links, PR list, a pinned dry-run verdict and a checklist read.

## Boundaries

- This feature defaults to off. A small github.com setup works unchanged without new settings. Keep live GitHub writes disabled. Changing host trust does not expand App permissions or allow token or private-key bytes in configuration.
- Ledger migration — no. Use the existing event log for a durable, nonsecret origin binding and keep capabilities in memory. Treat existing GitHub history without a binding as github.com history, retaining isolated fixture behavior.
- Ship one feature PR with tests, a short section in docs/ and the README status update.

## References

- parent — _bmad-output/initiative-a-larger-setup/tickets/epic-github-at-scale/epic-github-at-scale.md, Requirements R1
- guide — docs/features.md, Local GitHub reads and GitHub App credentials
- credentials — docs/secret-manager-reference.md

## Notes

- Decision: On 2026-12-19, the coordinator asked “Approve the list with all six recommended options?” Matt answered “Yes, all recommended”. Trust only one explicitly configured HTTPS GHES origin per project for REST, GraphQL and web bases. Bind credentials to that host and reject arbitrary API URLs (C2, C13, AD-12).
- Risk: high. A misdirected token exposes a repository.
- Extra check: Compare request traces for two projects with identical repository and installation IDs on different hosts.
