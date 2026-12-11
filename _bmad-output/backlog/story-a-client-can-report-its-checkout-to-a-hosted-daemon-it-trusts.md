---
id: 83
type: story
title: "A client can report its checkout to a hosted daemon it trusts"
parent: none
covers: []
after: []
assignee: ""
refined: false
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
- an opt-in that lets the operator name an HTTPS endpoint the client trusts with its checkout;
- `--token-id` with `--url`.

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
   **Given** the operator turns the opt-in on for one endpoint
   **When** the client connects to a URL that differs from the endpoint the opt-in names, such as another host, port or scheme, including through `PLOTROOM_URL`
   **Then** the client reports nothing to that URL
   **And** only the client's own configuration turns the opt-in on: a redirect to another origin, or anything else the server sends, never makes the client send the headers there.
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
   **Given** a bearer for a hosted endpoint stored on the client under a token ID
   **When** `plotroom connect --stdio --url <endpoint> --token-id <id>` runs, directly or through `plotroom watch` or `plotroom gate`
   **Then** the client authenticates with that bearer, and the bearer never appears on the command line, in a process listing or in a log line
   **And** an unknown ID is refused with an error that names the endpoint and not the token
   **And** `--token-id` together with `PLOTROOM_TOKEN` is still refused, because it names two credentials
   **And** `PLOTROOM_TOKEN` with `--url` works as today
   **And** a loopback URL, such as a port-forward, stays local as today and needs no opt-in.

   This criterion's Given and its refusal text wait on the second open question below: where the client stores the bearer.
7. **Directory-bound tokens give a clear answer**
   **Given** a token bound to a directory, used through a hosted endpoint with the opt-in on
   **When** the client calls a tool from inside the binding, and again from outside it
   **Then** the result follows the architect's answer to the first open question below: either the call from inside works and the call from outside is refused, or every call is refused with an error that names the cause (the server cannot check this binding) and not the token.

   Before the build starts, this criterion is narrowed to the one outcome the architect chooses. The second outcome's error is new: today's refusal names the binding, not the cause.
8. **Docs**
   **Given** `docs/running.md`
   **When** an operator reads the hosted-daemon section
   **Then** it shows how to turn the opt-in on for one endpoint and how to store a bearer for `--token-id`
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
- Open question (architect): how a directory-bound token is checked through a hosted daemon. Today the server resolves the reported directory's symlinks on its own filesystem, which a hosted server does not share with the client. Options include comparing the reported path as reported, without resolving it, or refusing bound tokens through a remote endpoint with a clear reason. Criterion 7 holds either way.
- Open question (architect): where the client finds the bearer for `--token-id` with a remote URL. The local token file is keyed by a local daemon's data directory, which a URL connection does not have. One option keys stored bearers by endpoint URL, with a command that saves one without putting it on the command line.
- Open question (architect): whether the opt-in is a `connect` flag beside `--url`, a client configuration entry keyed by URL, or both. Criterion 2 holds either way.
- Risk: high, because a wrong build sends local paths and branch names to a server the operator did not choose. One check beyond the criteria: an adversarial review of the opt-in and header path, covering URL normalization (case, default port, trailing slash, redirects) and the server's logs, so that a reported path is never written to a log line the operator did not expect.
- Severity: P2. The trial has a working port-forward, but its move to the hosted daemon waits on this.
