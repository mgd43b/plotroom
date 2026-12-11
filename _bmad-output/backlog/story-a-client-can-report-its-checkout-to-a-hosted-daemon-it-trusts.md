---
id: 83
type: story
title: "A client can report its checkout to a hosted daemon it trusts"
parent: none
covers: []
after: []
assignee: ""
refined: true
hitl: false
risk: high
severity: P2
tracker_id: "484"
remote: "https://github.com/mgd43b/plotroom/issues/484"
tracker_status: backlog
---

# A client can report its checkout to a hosted daemon it trusts

## Description

Lane sessions should work the same way against a hosted daemon as against a local one. Today the stdio proxy reports where a session works only to a local daemon: the private socket or a loopback URL. A remote endpoint learns nothing about the client's filesystem. That default is right, and it stays. A trial on a private consumer repository is moving its daemon to a Kubernetes cluster, and two limits stop its lanes there:

1. Against a hosted daemon over HTTPS:
   - every session of a shared worker holding two or more open lanes is read-only, because it reports no checkout;
   - a directory-bound token is refused, because it reports no directory.
2. `plotroom connect` refuses `--token-id` together with a remote target (`--url` or `PLOTROOM_URL`) or `PLOTROOM_TOKEN`. So a client of a hosted daemon must put the bearer in `PLOTROOM_TOKEN` through a wrapper script.

`docs/running.md` documents both limits. The trial's workaround is a supervised port-forward from a laptop, so that the daemon looks local.

This story adds two things:
- `--report-checkout` on `connect`, `watch` and `gate`, an opt-in that trusts the HTTPS endpoint in `--url` with the client's checkout;
- `--token-id` with `--url`.

It is scoped to the one consumer Plotroom has for now (see Notes), so it adds no endpoint list, no client configuration file and no new token store.

The opt-in is off by default. With it off, nothing changes.

The opt-in sends local paths and branch names to a remote server, so its security rules are requirements, not notes. As with the directory binding (#349) and the shared worker token (#375), a reported checkout tells sessions apart to stop mistakes. It is not access control: a client can report any path.

## Requirements

Verify:

1. **Off by default, and nothing changes when it is off**
   **Given** a client that connects to a remote URL without the opt-in for that endpoint
   **When** it makes any call
   **Then** the requests it sends are the ones it sends today, with no directory or checkout header
   **And** a shared worker with two or more open lanes is read-only as today, and a bound token is refused as today
   **And** it behaves as the docs describe a remote endpoint while the opt-in is off.
2. **The opt-in names one endpoint**
   **Given** `--report-checkout` on a `connect`, `watch` or `gate` command line
   **When** the same command line has no `--url`, or an empty one, whatever `PLOTROOM_URL` says
   **Then** the client refuses to start, and the endpoint in `--url` is the only one it ever reports to
   **And** a redirect to another origin, or anything else the server sends, never makes the client send the headers there.
3. **HTTPS only**
   **Given** the opt-in names a plaintext `http` URL to a host that is not loopback
   **When** the client starts
   **Then** it refuses to start, with an error that says the opt-in needs HTTPS, even when no bearer is set
   **And** it never sends a checkout or directory header in plaintext to a host that is not loopback, whatever the configuration
   **And** a TLS verification failure is refused as today, before any header is sent.
4. **A shared worker binds over HTTPS**
   **Given** the opt-in is on for an HTTPS endpoint, and a worker declared `shared` holds two open lanes on different branches
   **When** two sessions in the lanes' worktrees connect with the same worker token
   **Then** each one binds to its own lane, writes to it, and reads `pr_ci` and `ci_log` for it
   **And** each one is refused for the other lane, with the same reasons as against a local daemon.
5. **The same report as locally**
   **Given** the opt-in is on
   **When** the client reports its checkout
   **Then** it sends the same fields it sends to a local daemon: the session's directory, the checkout state, the worktree path, the branch and the default branch
   **And** after the session switches branch, the next request reports the new branch, with nothing cached
   **And** it offers `session_worktree` to Codex Desktop threads, as it does locally.
6. **`--token-id` works with `--url`**
   **Given** a bearer that is already in the client's token file under its token ID, whichever data directory it was issued for
   **When** `plotroom connect --stdio --url <endpoint> --token-id <id>` runs, directly or through `plotroom watch` or `plotroom gate`
   **Then** the client authenticates with that bearer, and the bearer never appears on the command line, in a process listing or in a log line
   **And** an unknown ID is refused with an error that names the endpoint and not the token
   **And** `--token-id` together with `PLOTROOM_TOKEN` is still refused, because it names two credentials
   **And** `PLOTROOM_TOKEN` with `--url` works as today
   **And** a loopback URL, such as a port-forward, stays local as today and needs no opt-in.
   **And** only flags on the command line count: an endpoint from `PLOTROOM_URL` or an ID from `PLOTROOM_TOKEN_ID` is refused with the other one, as today
   **And** an ID that the file holds with two different bearers is refused.
7. **Directory-bound tokens give a clear answer**
   **Given** a token bound to a directory by its real path on the client, used through a hosted endpoint with the opt-in on
   **When** the client calls a tool from inside the binding, and again from outside it
   **Then** the call from inside works, and the call from outside is refused with an error that names the binding and not the token
   **And** the server's check is unchanged: where the same path exists on the server, the server's own symlinks count, and the docs say so.
8. **Docs**
   **Given** `docs/running.md`
   **When** an operator reads the hosted-daemon section
   **Then** it shows how to turn the opt-in on for one endpoint, which tokens `--token-id` can find, and to use `PLOTROOM_TOKEN` for any other
   **And** it lists exactly what the opt-in discloses to the server: local paths (the session's directory and its worktree), the checkout state, and branch names (the current branch and the default branch)
   **And** it says that the opt-in is off by default, works only over HTTPS, and is not access control
   **And** the paragraph on older clients and remote daemons is updated to match.

## Done when

A live check on kind, with the Helm chart serving the daemon behind an HTTPS endpoint the client trusts through a test CA (`SSL_CERT_FILE`), and two lane worktrees of a scratch repository under one `shared` worker:

- With the opt-in **off**: the requests that reach the daemon carry no directory or checkout header (captured on the server side of the TLS endpoint), both sessions are read-only, and a bound token is refused, as today.
- With the opt-in **on**: each session writes to its own lane and is refused for the other, through `plotroom connect --stdio --url <endpoint> --token-id <id>` with no wrapper script and no port-forward.
- A bound token used through the endpoint gives the outcome criterion 7 settles.
- The same client pointed at an `http` URL with the opt-in refuses to start.

## Boundaries

- Must not change: what a client sends to a remote endpoint without the opt-in, or to a local daemon in any case.
- Must not change: the token's role and project. A reported checkout only narrows what a session may do, never grants anything (#375).
- Must not change: the daemon's existing reasons for an unbound session, and the refusal of `--token-id` with `PLOTROOM_TOKEN`.
- Out: making a reported checkout or directory into access control, and any change to how the daemon serves HTTP or terminates TLS.

## References

- related — https://github.com/mgd43b/plotroom/issues/349, binding a token to one working directory (the server checks the binding)
- related — https://github.com/mgd43b/plotroom/issues/375, sharing one worker token between lane sessions (the checkout report and lane binding)
- related — https://github.com/mgd43b/plotroom/issues/388, `session_worktree` for Codex Desktop threads
- docs — docs/running.md, sections "Limit a token to one directory" and "Share one worker token between lane sessions" (paragraph "Older clients and remote daemons")
- initiative — _bmad-output/initiative-orchestration-control-plane/initiative-orchestration-control-plane.md, Requirements R24 and the Done when line on local and hosted instances
- architecture — _bmad-output/initiative-orchestration-control-plane/architecture-orchestration-control-plane/architecture-orchestration-control-plane.md, AD-7 (transport) and AD-8 (identity)

## Notes

- Decision: 2026-12-11, filed as a standalone backlog story on mgd43b's go-ahead: "Yes, ticket it". Requested by a trial on a private consumer repository whose daemon is moving to a self-hosted Kubernetes cluster.
- Decision: 2026-12-11, placed in the backlog, not under an epic. The work is the client side of R24, a daemon that runs locally and hosted, and of the initiative's Done when line that the same MCP clients work against both. R24's epics (#1 Server and ledger, #11 Helm chart) are closed, and the story extends #349 and #375, both standalone backlog stories. The open epics, #4 Merge controller and #9 Clerk migration, do not own the proxy or tokens. The webhooks work (R29, AD-19) got a new requirement and decision because it added a new inbound surface. This story adds none.
- Scope change: no Requirements line or architecture decision changes. The story changes a documented limit that #349 and #375 delivered, "the proxy reports its directory only to a local daemon … never to a remote endpoint", into a default with an opt-in. If the answer to the first open question changes how the server checks a binding, the architect decides whether AD-8 needs a line.
- Scope: 2026-12-11, on mgd43b's word, what one private consumer repository needs and no more. A wider form waits for a second consumer.
- Decision: 2026-12-11, go-ahead to build. mgd43b, on why the hosted endpoint comes before the trial: "to make it easier to trial", "to give it a fair shot".
- Ruling (coordinator, 2026-12-11; first open question): a bound token works through a trusted hosted endpoint, with no server change. The proxy reports a symlink-free working directory, and the server's resolving is lexical for a path it does not have. The docs tell the operator to bind the path `pwd -P` prints on the client.
- Ruling (second): `--token-id` with `--url` looks the ID up across the client's token file. There is no store keyed by endpoint and no save command, so it finds only a token `plotroom token issue` saved on that machine. Both flags must be on the command line.
- Ruling (third): a flag on `connect`, `watch` and `gate`, with no environment variable and no configuration entry. `--url` on the same command line names the endpoint, so there is no second URL to normalize and compare.
- Risk: high, because a wrong build sends local paths and branch names to a server the operator did not choose. One check beyond the criteria: an adversarial review of the opt-in and header path, covering how the trusted URL is chosen (an inherited `PLOTROOM_URL`, an empty `--url`, redirects) and the server's logs, so that a reported path is never written to a log line the operator did not expect.
- Severity: P2. The trial has a working port-forward, but its move to the hosted daemon waits on this.
