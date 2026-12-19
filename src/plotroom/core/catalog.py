"""The catalog: the one place later stories register event kinds and commands."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial

from plotroom.core.actions import ACTION_FIELDS, FAILED_ACTION
from plotroom.core.ask_checks import ASK_ITEMS
from plotroom.core.asks import record_ask
from plotroom.core.branch_updates import (
    BRANCH_UPDATE_ATTEMPT_PIN,
    BRANCH_UPDATE_AUTHORIZED,
    BRANCH_UPDATE_AUTHORIZED_FIELDS,
    BRANCH_UPDATE_CONFLICT,
    BRANCH_UPDATE_DECLINED,
    BRANCH_UPDATE_FIELDS,
    BRANCH_UPDATE_RECONCILIATION,
    BRANCH_UPDATE_STAGED,
    BRANCH_UPDATED,
    BRANCH_UPDATED_FIELDS,
)
from plotroom.core.bridge import complete_bridge, lease_bridge, receive_bridge
from plotroom.core.briefs import BRIEF
from plotroom.core.budgets import (
    BUDGET_ARGS,
    BUDGET_ITEM,
    BUDGET_THRESHOLD,
    BUDGET_THRESHOLD_FIELDS,
    budget_open,
    validate_openrouter_budget,
)
from plotroom.core.checklist_reminders import CHECKLIST_REMINDER_ITEM
from plotroom.core.checklists import (
    CHECKLIST_ARG,
    CHECKLIST_DROPPED,
    CHECKLIST_EMPTY,
    CHECKLIST_EMPTY_FIELDS,
)
from plotroom.core.claim_release import RELEASE_PROPOSAL
from plotroom.core.claims import CLAIM_OVERLAP, PR_CLAIM_OVERLAP, TICKET_TREE_MOVE, claim, release
from plotroom.core.clerk_import import (
    CLERK_IMPORT_ENTRY,
    CLERK_IMPORT_ENTRY_FIELDS,
    CLERK_IMPORT_ITEMS,
    clerk_import,
)
from plotroom.core.commands import Command, CommandRegistry
from plotroom.core.conflicts import REMERGE, WARNING
from plotroom.core.deploy_window import freeze, unfreeze
from plotroom.core.events import EventKind, EventRegistry, FieldSpec
from plotroom.core.evidence import (
    EVIDENCE_ITEMS,
    EvidencePolicy,
    observe_release,
    record_receipt,
    sync_requirements,
)
from plotroom.core.github import PR_FIELDS, PR_KINDS
from plotroom.core.github_projection import GITHUB_FIELDS, REPOSITORY
from plotroom.core.human_queue import DECISION_FIELDS, decide, with_reference
from plotroom.core.intake import (
    CLAUDE_APPENDERS,
    INBOUND_MESSAGE,
    SESSION_FIELD,
    SESSION_MESSAGE,
    TURN_FIELDS,
    TURN_REPORT,
)
from plotroom.core.lane_merge_notice import LANE_MERGE_UNROUTED_ITEM, LANE_MERGED_ITEM
from plotroom.core.lanes import (
    LANE_BRANCH_CHANGED,
    LANE_BRANCH_FIELDS,
    LANE_WAITING,
    LANE_WAITING_CLEARED,
    LANE_WAITING_CLEARED_FIELDS,
    archive_lane,
    archive_settle,
    checklist_done,
    checklist_import,
    checklist_move,
    owns_lane,
    owns_run,
    ready_lane,
    set_lane_branch,
    start_lane,
    update_lane,
)
from plotroom.core.main_red import (
    MAIN_RED_CLEARED,
    MAIN_RED_CLEARED_FIELDS,
    MAIN_RED_FIELDS,
    MAIN_RED_ITEM,
    MAIN_RED_REPORTED,
    MAIN_UNVERIFIED_ITEM,
)
from plotroom.core.merge_controller import MERGE_EVENTS, MERGE_ITEMS
from plotroom.core.merge_flakes import (
    FAILURE_FIELDS,
    FLAKE_CANDIDATE,
    FLAKE_EVENT,
    FLAKE_FIELDS,
    MAIN_FLAKE_EVENT,
)
from plotroom.core.next_items import ItemKind, ack, ack_kind, owns_ack
from plotroom.core.operator_goals import set_goal
from plotroom.core.outbox import complete_outbox, lease_outbox
from plotroom.core.pickup import (
    MISSED_PICKUP,
    PickupPolicy,
    PickupSettings,
    acknowledge,
    owns_worker_lane,
    prepare_urgent,
)
from plotroom.core.pickup_stops import WORKER_STOPPED, worker_status
from plotroom.core.remote_jobs import (
    JobTarget,
    cancel_job,
    check_cancel,
    report_job,
    report_outcome,
    request_job,
    start_job,
)
from plotroom.core.reports import DEPLOY_ARGS, DEPLOY_FIELDS, DEPLOY_STATUS, deploy_report
from plotroom.core.roles import WriterRule, WriterRules
from plotroom.core.routing import ACTION_KIND, MISSING_ROUTE, route, route_request
from plotroom.core.run_reports import RUN_FIELDS, RUN_ID, RUN_STATE, RUN_STATUS, run_report
from plotroom.core.trains import TRAIN_CHANGED, TRAIN_FIELDS, TRAIN_REVIEW, TRAIN_VERIFIED
from plotroom.core.trigger_actions import (
    ARCHIVE_ITEM,
    MARK_FIELDS,
    NOTIFICATION_ITEM,
    DeliveryRoute,
)
from plotroom.core.triggers import (
    TRIGGER_FIRED,
    TRIGGER_FIRED_FIELDS,
    LeafRegistry,
    build_leaf_registry,
    cancel_trigger,
    create_trigger,
)
from plotroom.core.watchers import MISSING_WATCHER
from plotroom.core.work_items import IDLE_WORKER


@dataclass(frozen=True)
class Catalog:
    events: EventRegistry
    commands: CommandRegistry
    items: dict[str, ItemKind] = field(default_factory=lambda: {})
    trigger_leaves: LeafRegistry | None = None
    workers: frozenset[str] = frozenset()
    shared_workers: frozenset[str] = frozenset()  # one token, many sessions: scoped by branch
    read_roles: Mapping[str, frozenset[str]] = field(default_factory=lambda: {})
    decision_log_enabled: bool = False
    remote_jobs: frozenset[JobTarget] = frozenset()
    pickup: PickupSettings | None = None
    evidence: EvidencePolicy | None = None
    delivery_routes: Mapping[str, DeliveryRoute] = field(default_factory=lambda: {})

    def register_item(self, kind: ItemKind) -> None:
        if kind.name in self.items:
            raise ValueError(f"next item kind {kind.name!r} is already registered")
        self.items[kind.name] = kind

    @property
    def writer_rules(self) -> WriterRules:
        return self.events.writer_rules


def build_catalog(
    workers: frozenset[str] = frozenset(),
    *,
    shared_workers: frozenset[str] = frozenset(),
    github_repository: str | None = None,
    human_login: str | None = None,
    decision_log: str | None = None,
    delivery_routes: Mapping[str, DeliveryRoute] | None = None,
    image_jobs: tuple[str, ...] = (),
    lane_idle_minutes: int = 15,
    openrouter_bindings: Mapping[str, str] | None = None,
    check_openrouter_cap: Callable[[str, float], Awaitable[bool]] | None = None,
) -> Catalog:
    """Every kind and command the server knows."""
    events = EventRegistry()
    leaves = build_leaf_registry(image_jobs=image_jobs, lane_idle_minutes=lane_idle_minutes)
    routes: Mapping[str, DeliveryRoute] = delivery_routes if delivery_routes is not None else {}
    catalog = Catalog(
        events,
        CommandRegistry(events),
        trigger_leaves=leaves,
        decision_log_enabled=decision_log is not None,
        workers=workers,
        shared_workers=shared_workers,
        read_roles={BRIEF: frozenset({"orchestrator"})},
        delivery_routes=routes,
    )
    catalog.commands.register(
        Command(
            "budget_open",
            BUDGET_ARGS,
            partial(
                budget_open,
                openrouter_bindings=openrouter_bindings
                if check_openrouter_cap is not None
                else None,
            ),
            preflight=partial(validate_openrouter_budget, check=check_openrouter_cap)
            if check_openrouter_cap is not None
            else None,
        ),
        rules=(WriterRule("orchestrator"),),
    )
    events.register(EventKind(BUDGET_THRESHOLD, BUDGET_THRESHOLD_FIELDS, frozenset({"system"})))
    catalog.register_item(BUDGET_ITEM)
    catalog.commands.register(
        Command(
            "ack_kind",
            (FieldSpec("kind", "str"),),
            ack_kind,
            record_if=lambda result: result["acknowledged"] > 0,
        ),
        rules=(WriterRule("orchestrator"),),
    )
    catalog.commands.register(
        Command(
            "ack",
            (FieldSpec("item", "str"), FieldSpec("outcome", "str", required=False)),
            ack,
            record_if=lambda result: bool(result["changed"]),
        ),
        rules=(
            WriterRule("orchestrator"),
            WriterRule("worker", owns_ack),
            WriterRule("clerk", owns_ack),
            WriterRule("bridge", owns_ack),
        ),
    )
    catalog.register_item(ItemKind(FAILED_ACTION, 10, False, ("Inspect the failed action",)))
    catalog.register_item(
        ItemKind(BRANCH_UPDATE_CONFLICT, 10, False, ("Resolve the branch update conflict",))
    )
    catalog.register_item(
        ItemKind(
            BRANCH_UPDATE_RECONCILIATION,
            10,
            True,
            ("Reconcile the fixture branch update receipt",),
            acknowledgeable=False,
        )
    )
    events.register(EventKind(BRANCH_UPDATE_STAGED, BRANCH_UPDATE_FIELDS, frozenset({"system"})))
    events.register(
        EventKind(BRANCH_UPDATE_AUTHORIZED, BRANCH_UPDATE_AUTHORIZED_FIELDS, frozenset({"system"}))
    )
    events.register(
        EventKind(
            BRANCH_UPDATE_ATTEMPT_PIN,
            (FieldSpec("authorization", "str"),),
            frozenset({"system"}),
        )
    )
    events.register(
        EventKind(
            BRANCH_UPDATE_DECLINED,
            (FieldSpec("sent", "bool"),),
            frozenset({"system"}),
        )
    )
    events.register(EventKind(BRANCH_UPDATED, BRANCH_UPDATED_FIELDS, frozenset({"system"})))
    for kind in (TRAIN_CHANGED, TRAIN_VERIFIED):
        events.register(EventKind(kind, TRAIN_FIELDS, frozenset({"system"})))
    catalog.register_item(TRAIN_REVIEW)
    for kind, fields in MERGE_EVENTS.items():
        events.register(EventKind(kind, fields, frozenset({"system"})))
    for item_kind in MERGE_ITEMS:
        catalog.register_item(item_kind)
    events.register(EventKind("core.tick", (), frozenset({"system"})))
    events.register(EventKind(CHECKLIST_EMPTY, CHECKLIST_EMPTY_FIELDS, frozenset({"system"})))
    events.register(EventKind(MAIN_RED_REPORTED, MAIN_RED_FIELDS, frozenset({"system"})))
    events.register(EventKind(MAIN_RED_CLEARED, MAIN_RED_CLEARED_FIELDS, frozenset({"system"})))
    catalog.register_item(MAIN_RED_ITEM)
    catalog.register_item(MAIN_UNVERIFIED_ITEM)
    catalog.register_item(LANE_MERGE_UNROUTED_ITEM)
    catalog.register_item(LANE_MERGED_ITEM)
    catalog.register_item(CHECKLIST_REMINDER_ITEM)
    catalog.register_item(
        ItemKind(
            CHECKLIST_DROPPED,
            10,
            True,
            ("Declare the item's steps again while the PR is open; once merged, follow them up",),
        )
    )
    events.register(EventKind(FLAKE_EVENT, FLAKE_FIELDS, frozenset({"system"})))
    events.register(EventKind(MAIN_FLAKE_EVENT, FAILURE_FIELDS, frozenset({"system"})))
    catalog.register_item(ItemKind(FLAKE_CANDIDATE, 10, False, ("Investigate the flaky check",)))
    events.register(
        EventKind("github.origin_bound", (FieldSpec("origin", "str"),), frozenset({"system"}))
    )
    for name, fields in GITHUB_FIELDS.items():
        events.register(EventKind(f"github.{name}", (REPOSITORY, *fields), frozenset({"system"})))
    for kind in PR_KINDS:
        events.register(EventKind(kind, PR_FIELDS, frozenset({"system"})))
    events.register(
        EventKind(
            "switchboard.message",
            (FieldSpec("sender", "str"), FieldSpec("worker", "str", required=False)),
            frozenset({"system"}),
        )
    )
    events.register(EventKind(TURN_REPORT, TURN_FIELDS, CLAUDE_APPENDERS))
    events.register(
        EventKind(
            SESSION_MESSAGE,
            (
                SESSION_FIELD,
                FieldSpec("worker", "str", required=False),
                FieldSpec("item", "str", required=False),
            ),
            CLAUDE_APPENDERS,
        )
    )
    catalog.register_item(
        ItemKind(INBOUND_MESSAGE, 20, False, ("Read and acknowledge the message",))
    )
    for status in ("attempt", "done", "failed"):
        events.register(EventKind(f"core.action_{status}", ACTION_FIELDS, frozenset({"system"})))
    catalog.register_item(ItemKind(LANE_WAITING, 20, True, ("Reply to the worker",)))
    catalog.register_item(ItemKind(IDLE_WORKER, 40, True, ("Start a lane for the worker",)))
    catalog.register_item(
        ItemKind(MISSING_WATCHER, 30, True, ("Start plotroom watch for this role",))
    )
    lane = FieldSpec("lane", "str")
    orchestrator = (WriterRule("orchestrator"),)
    catalog.commands.register(
        Command(
            "goal_set",
            (FieldSpec("name", "str"), FieldSpec("text", "str")),
            partial(set_goal, repository=github_repository),
        ),
        rules=orchestrator,
    )
    catalog.register_item(MISSING_ROUTE)
    catalog.commands.register(Command("route", (ACTION_KIND, lane), route), rules=orchestrator)
    catalog.commands.register(
        Command("route_request", (ACTION_KIND,), route_request), rules=orchestrator
    )
    catalog.commands.register(
        Command("freeze", (FieldSpec("reason", "str"),), freeze), rules=orchestrator
    )
    catalog.commands.register(Command("unfreeze", (), unfreeze), rules=orchestrator)
    for item_kind in ASK_ITEMS:
        catalog.register_item(item_kind)
    catalog.commands.register(
        with_reference(
            Command(
                "ask",
                (
                    FieldSpec("issue", "int"),
                    FieldSpec("text", "str"),
                    FieldSpec("options", "array"),
                    FieldSpec("comment_id", "int"),
                ),
                partial(record_ask, repository=github_repository),
            ),
            "ask",
            decision_log,
        ),
        rules=orchestrator,
    )
    catalog.commands.register(
        with_reference(
            Command(
                "decide",
                DECISION_FIELDS,
                partial(decide, repository=github_repository, human_login=human_login),
            ),
            "decision",
            decision_log,
        ),
        rules=orchestrator,
    )
    # Historical alerts remain readable and acknowledgeable after the policy is removed.
    catalog.register_item(MISSED_PICKUP)
    catalog.register_item(WORKER_STOPPED)
    owner = (*orchestrator, WriterRule("worker", owns_lane))
    events.register(EventKind(DEPLOY_STATUS, DEPLOY_FIELDS, frozenset({"system"})))
    catalog.commands.register(
        Command(
            "deploy_report",
            (lane, *DEPLOY_ARGS),
            deploy_report,
            record_if=lambda result: bool(result["created"]),
        ),
        rules=(WriterRule("worker", owns_lane),),
    )
    catalog.register_item(ItemKind(WARNING, 10, True, ("Coordinate the conflicting PRs",)))
    catalog.register_item(
        ItemKind(REMERGE, 10, False, ("Re-merge now from the updated default branch",))
    )
    catalog.register_item(RELEASE_PROPOSAL)
    catalog.register_item(ItemKind(CLAIM_OVERLAP, 10, True, ("Coordinate the lane claims",)))
    catalog.register_item(ItemKind(PR_CLAIM_OVERLAP, 10, True, ("Coordinate the PR and claim",)))
    catalog.register_item(
        ItemKind(TICKET_TREE_MOVE, 10, True, ("Coordinate the move with the editing PRs",))
    )
    globs = FieldSpec("globs", "array")
    catalog.commands.register(
        Command(
            "claim",
            (
                lane,
                globs,
                FieldSpec("reason", "str"),
                FieldSpec("item", "str", required=False),
                FieldSpec("branch", "str", required=False),
            ),
            claim,
            record_if=lambda result: bool(result["changed"]),
        ),
        rules=owner,
    )
    catalog.commands.register(
        Command(
            "release",
            (lane, globs, FieldSpec("proposal", "str", required=False)),
            release,
            record_if=lambda result: bool(result["changed"]),
        ),
        rules=owner,
    )
    catalog.commands.register(
        Command(
            "lane_start",
            (
                lane,
                FieldSpec("worker", "str"),
                FieldSpec("branch", "str"),
                FieldSpec("work_items", "array"),
                FieldSpec("branch_pattern", "str", required=False),
            ),
            partial(start_lane, workers=workers, repository=github_repository),
        ),
        rules=orchestrator,
    )
    catalog.commands.register(
        Command(
            "lane_update",
            (
                lane,
                FieldSpec("waiting_on", "str"),
                FieldSpec("item", "str", required=False),
                FieldSpec("unpushed", "bool", required=False),
            ),
            update_lane,
        ),
        rules=owner,
    )
    catalog.commands.register(
        Command(
            "lane_ready",
            (lane, FieldSpec("pr", "int"), FieldSpec("head_sha", "str"), CHECKLIST_ARG),
            partial(ready_lane, repository=github_repository),
        ),
        rules=owner,
    )
    catalog.commands.register(
        Command("lane_archive", (lane,), partial(archive_lane, workers=workers)), rules=orchestrator
    )
    catalog.commands.register(
        Command(
            "lane_archive_settle",
            (lane, FieldSpec("reason", "str"), FieldSpec("evidence", "object", required=False)),
            partial(archive_settle, workers=workers, repository=github_repository),
            lane_scoped=True,
        ),
        rules=orchestrator,
    )
    events.register(EventKind(LANE_BRANCH_CHANGED, LANE_BRANCH_FIELDS, frozenset({"system"})))
    events.register(
        EventKind(LANE_WAITING_CLEARED, LANE_WAITING_CLEARED_FIELDS, frozenset({"system"}))
    )
    catalog.commands.register(
        Command("lane_branch", (lane, FieldSpec("branch", "str")), set_lane_branch),
        rules=orchestrator,
    )
    catalog.commands.register(
        Command(
            "checklist_done",
            (
                lane,
                FieldSpec("step", "str", required=False),
                FieldSpec("step_id", "int", required=False),
                FieldSpec("follow_up_id", "str", required=False),
                FieldSpec("ref", "str", required=False),
            ),
            partial(checklist_done, repository=github_repository),
            record_if=lambda result: bool(result["changed"]),
            lane_scoped=True,
        ),
        rules=owner,
    )
    catalog.commands.register(
        Command(
            "checklist_move",
            (
                lane,
                FieldSpec("destination", "str"),
                FieldSpec("step", "str", required=False),
                FieldSpec("step_id", "int", required=False),
            ),
            checklist_move,
            lane_scoped=True,
        ),
        rules=orchestrator,
    )
    catalog.commands.register(
        Command(
            "checklist_import",
            (lane, FieldSpec("rows", "array")),
            partial(checklist_import, repository=github_repository),
            lane_scoped=True,
        ),
        rules=orchestrator,
    )
    events.register(EventKind(CLERK_IMPORT_ENTRY, CLERK_IMPORT_ENTRY_FIELDS, frozenset({"system"})))
    for kind in CLERK_IMPORT_ITEMS:
        catalog.register_item(kind)
    catalog.commands.register(
        Command(
            "clerk_import",
            (
                FieldSpec("triggers", "array"),
                FieldSpec("pulls", "array"),
                FieldSpec("skips", "array"),
                FieldSpec("ledger_repository", "str", required=False),
            ),
            partial(
                clerk_import,
                repository=github_repository,
                workers=workers,
                registry=leaves,
                delivery_routes=routes,
            ),
        ),
        rules=orchestrator,
    )
    events.register(EventKind(RUN_STATUS, RUN_FIELDS, frozenset({"system"})))
    catalog.commands.register(
        Command("run_report", (lane, RUN_ID, RUN_STATE), run_report),
        rules=(WriterRule("worker", owns_run),),
    )
    catalog.register_item(NOTIFICATION_ITEM)
    catalog.register_item(ARCHIVE_ITEM)
    events.register(EventKind("core.lane_marked", MARK_FIELDS, frozenset({"system"})))
    events.register(EventKind(TRIGGER_FIRED, TRIGGER_FIRED_FIELDS, frozenset({"system"})))
    catalog.commands.register(
        Command(
            "trigger",
            (
                FieldSpec("mode", "str", required=False),
                FieldSpec("predicate", "object"),
                FieldSpec("action", "object"),
                FieldSpec("lane", "str", required=False),
                FieldSpec("imported_fired", "bool", required=False),
            ),
            partial(
                create_trigger,
                registry=leaves,
                repository=github_repository,
                delivery_routes=routes,
            ),
        ),
        rules=orchestrator,
    )
    catalog.commands.register(
        Command("cancel", (FieldSpec("trigger_id", "str"),), cancel_trigger), rules=orchestrator
    )
    drain = (WriterRule("drain"),)
    catalog.commands.register(
        Command(
            "outbox_lease",
            (),
            lease_outbox,
            record_if=lambda result: result["lease"] is not None,
        ),
        rules=drain,
    )
    catalog.commands.register(
        Command("outbox_done", (FieldSpec("act_id", "str"),), complete_outbox), rules=drain
    )
    return catalog


def register_remote_jobs(catalog: Catalog, targets: frozenset[JobTarget]) -> Catalog:
    if not targets:
        return catalog
    orchestrator = (WriterRule("orchestrator"),)
    worker = (
        WriterRule("worker", partial(owns_worker_lane, shared_workers=catalog.shared_workers)),
    )
    base = (FieldSpec("lane", "str"), FieldSpec("request", "str"))
    job = (*base, FieldSpec("job_id", "str"))
    host = FieldSpec("host", "str")
    check = (
        *job,
        host,
        FieldSpec("state", "str"),
        FieldSpec("observed_at", "str"),
        FieldSpec("instance", "str", required=False),
    )
    cancel = FieldSpec("cancel_id", "str")
    catalog.commands.register(
        Command(
            "remote_job_request",
            (*base, host, FieldSpec("name", "str")),
            request_job,
            lane_scoped=True,
        ),
        rules=orchestrator,
    )
    catalog.commands.register(
        Command("remote_job_cancel", (*job, cancel), cancel_job, lane_scoped=True),
        rules=orchestrator,
    )
    catalog.commands.register(
        Command("remote_job_start", job, start_job, lane_scoped=True), rules=worker
    )
    catalog.commands.register(
        Command(
            "remote_job_report",
            (
                *check,
                FieldSpec("log_path", "str"),
                FieldSpec("result_path", "str"),
                FieldSpec("exit_status", "int", required=False),
                FieldSpec("body", "str", required=False),
            ),
            report_job,
            lane_scoped=True,
        ),
        rules=worker,
    )
    catalog.commands.register(
        Command("remote_job_dispatch_cancel", (*check, cancel), check_cancel, lane_scoped=True),
        rules=worker,
    )
    catalog.commands.register(
        Command(
            "remote_job_outcome",
            (*base, cancel, FieldSpec("key", "str"), FieldSpec("outcome", "str")),
            report_outcome,
            lane_scoped=True,
        ),
        rules=worker,
    )
    return replace(catalog, remote_jobs=targets)


def register_evidence(catalog: Catalog, evidence: EvidencePolicy) -> Catalog:
    lane = FieldSpec("lane", "str")
    orchestrator = (WriterRule("orchestrator"),)
    for item_kind in EVIDENCE_ITEMS:
        catalog.register_item(item_kind)
    worker = WriterRule("worker", partial(owns_worker_lane, shared_workers=catalog.shared_workers))
    work = FieldSpec("work_item", "str")
    common = (FieldSpec("project", "str"), lane, FieldSpec("environment", "str"))
    catalog.commands.register(
        Command("evidence_sync", (work,), partial(sync_requirements, policy=evidence)),
        rules=orchestrator,
    )
    catalog.commands.register(
        Command(
            "evidence_release",
            (*common, FieldSpec("release", "str"), FieldSpec("succeeded", "bool")),
            partial(observe_release, policy=evidence),
            lane_scoped=True,
        ),
        rules=(worker,),
    )
    catalog.commands.register(
        Command(
            "evidence_receipt",
            (
                *common,
                work,
                FieldSpec("version", "int"),
                FieldSpec("kind", "str"),
                FieldSpec("sequence", "int"),
                FieldSpec("passed", "bool"),
                FieldSpec("reference", "str"),
                FieldSpec("release", "str", required=False),
                FieldSpec("reason", "str", required=False),
            ),
            partial(record_receipt, policy=evidence),
            lane_scoped=True,
        ),
        rules=(worker,),
    )
    return replace(catalog, evidence=evidence)


def register_pickup(catalog: Catalog, pickup_policy: PickupPolicy, board: str | None) -> Catalog:
    shared_workers = catalog.shared_workers
    settings = PickupSettings(pickup_policy, catalog.delivery_routes, shared_workers, board)
    lane = FieldSpec("lane", "str")
    orchestrator = (WriterRule("orchestrator"),)
    worker = WriterRule("worker", partial(owns_worker_lane, shared_workers=shared_workers))
    catalog.commands.register(
        Command(
            "urgent_send",
            (lane, FieldSpec("text", "str"), FieldSpec("item", "str", required=False)),
            partial(prepare_urgent, policy=pickup_policy),
            lane_scoped=True,
        ),
        rules=orchestrator,
    )
    catalog.commands.register(
        Command("pickup", (lane, FieldSpec("message", "str")), acknowledge, lane_scoped=True),
        rules=(worker,),
    )
    catalog.commands.register(
        Command(
            "worker_status", (lane, FieldSpec("status", "str")), worker_status, lane_scoped=True
        ),
        rules=(*orchestrator, worker),
    )
    return replace(catalog, pickup=settings)


def register_bridge(
    catalog: Catalog,
    board: str,
    senders: Mapping[str, str],
    routes: Mapping[str, DeliveryRoute],
    action_attempts: int = 3,
) -> None:
    bridge = (WriterRule("bridge"),)
    relay_routes = {
        worker: route for worker, route in routes.items() if route.channel == "switchboard"
    }
    catalog.commands.register(
        Command(
            "bridge_receive",
            (
                FieldSpec("board", "str"),
                FieldSpec("message_id", "int"),
                FieldSpec("sender", "str"),
                FieldSpec("body", "str"),
            ),
            partial(receive_bridge, board=board, senders=senders),
        ),
        rules=bridge,
    )
    catalog.commands.register(
        Command(
            "bridge_lease",
            (FieldSpec("board", "str"),),
            partial(
                lease_bridge, routes=relay_routes, board=board, action_attempts=action_attempts
            ),
            record_if=lambda result: result["lease"] is not None,
        ),
        rules=bridge,
    )
    catalog.commands.register(
        Command(
            "bridge_done",
            (FieldSpec("act_id", "str"),),
            partial(complete_bridge, workers=tuple(relay_routes)),
        ),
        rules=bridge,
    )
