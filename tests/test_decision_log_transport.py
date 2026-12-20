"""Authenticated reference and full-copy variants through HTTP and stdio."""

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import authenticated_client, write_config
from patience import hang_guard
from plotroom.app.config import ConfigError, load_config
from plotroom.app.serve import Daemon
from test_daemon import bearer, run_daemon, stop
from test_epic3_e2e import REPO, LocalPlotroom, tools
from test_epic3_e2e import local_plotroom as local_plotroom
from test_epic7_e2e import HUMAN, RECENT, ask_items, comment, issue, observe_github
from test_epic7_e2e import queue_plotroom as queue_plotroom
from test_transport_contract import connection, message


async def test_mixed_projects_advertise_only_their_own_forms(tmp_path: Path) -> None:
    path = write_config(tmp_path, projects=("plain", "linked"))
    with path.open("a", encoding="utf-8") as file:
        file.write('decision_log = "decisions/{entry_id}.md"\n')
    config = load_config(path, {})
    tokens = {name: bearer(config, name) for name in config.projects}
    daemon = Daemon(config)
    task, port = await run_daemon(daemon)
    try:
        for name in ("plain", "linked", "plain"):
            async with authenticated_client(f"http://127.0.0.1:{port}/mcp", tokens[name]) as client:
                schemas = {
                    tool.name: tool.input_schema for tool in (await client.list_tools()).tools
                }
                for command in ("decide", "ask"):
                    schema = schemas[command]
                    assert ("reference" in schema["properties"]) == (name == "linked")
                    assert (schema["required"] == ["request_id"]) == (name == "linked")
    finally:
        await stop(daemon, task)


def test_invalid_config_does_not_echo_destination(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    with config.open("a", encoding="utf-8") as file:
        file.write('decision_log = "https://secret.example/../{entry_id}"\n')
    with pytest.raises(ConfigError, match="decision_log") as exc:
        load_config(config, {})
    assert "secret.example" not in str(exc.value)


@pytest.mark.parametrize("transport", ["http", "stdio"])
async def test_small_github_project_keeps_full_copy_contract(
    queue_plotroom: LocalPlotroom, transport: str
) -> None:
    async with (
        hang_guard(),
        queue_plotroom.serve() as (endpoint, ledger),
        connection(endpoint, transport, "modern") as send,
        tools(endpoint, transport) as call,
    ):
        listed = await send(message("modern", 1, "tools/list"))
        schemas = {tool["name"]: tool["inputSchema"] for tool in listed["result"]["tools"]}
        for name, fields in (
            ("ask", {"issue", "comment_id", "text", "options", "request_id"}),
            ("decide", {"who", "exact_words", "where_ref", "governs", "settles", "request_id"}),
        ):
            assert set(schemas[name]["properties"]) == fields
            assert set(schemas[name]["required"]) == fields
        words = "  Café\r\nAnswer  "
        await observe_github(
            ledger, [issue(1, comments=1)], (comment(1, 101, words, HUMAN, RECENT),)
        )
        ask = await call(
            "ask", issue=1, comment_id=101, text=words, options=["A"], request_id="ask"
        )
        args = {
            "who": HUMAN,
            "where_ref": {
                "kind": "github_comment",
                "repository": REPO,
                "issue": 1,
                "comment_id": 101,
            },
            "governs": [f"{REPO}#1"],
            "settles": [ask["ask_id"]],
        }
        await call(
            "decide",
            request_id="mismatch",
            exact_words=words.replace("\r", ""),
            error="invalid",
            **args,
        )
        decision = await call("decide", request_id="reply", exact_words=words, **args)
        assert (await call("asks"))["asks"][0]["settled_by"] == decision["decision_id"]
        assert (await call("decisions"))["decisions"][0]["exact_words"] == words
        hits = (await call("search", text="Café", kinds=["decision", "ask"]))["hits"]
        assert {hit["id"] for hit in hits} == {decision["decision_id"], ask["ask_id"]}
        assert all(hit["excerpt"] == words and "mode" not in hit for hit in hits)


@pytest.mark.parametrize("transport", ["http", "stdio"])
async def test_authenticated_reference_and_verbatim_copy(
    queue_plotroom: LocalPlotroom, transport: str
) -> None:
    config = queue_plotroom.config
    config.write_text(
        config.read_text().replace(
            "[projects.demo]\n",
            '[projects.demo]\ndecision_log = "https://example.org/privatefolder/{entry_id}"\n',
        )
    )
    ref = {"entry_id": "entry77"}
    async with (
        hang_guard(),
        queue_plotroom.serve() as (endpoint, ledger),
        tools(endpoint, transport) as call,
        tools(endpoint, transport, token=endpoint.worker) as worker,
    ):
        await observe_github(
            ledger, [issue(1, comments=1)], (comment(1, 101, "null [1, 2]", HUMAN, RECENT),)
        )
        for tool in ("ask", "decide"):
            refusal = await worker(tool, request_id=tool, reference=ref, error="forbidden")
            assert "privatefolder" not in str(refusal)
        async with connection(endpoint, transport, "modern") as send:
            malformed: list[tuple[str, dict[str, Any]]] = [
                ("decide", {"reference": ref, "project": "foreign"}),
                ("decide", {"reference": json.dumps(ref)}),
                ("ask", {"reference": json.dumps(ref)}),
                ("ask", {"reference": {**ref, "project": "foreign"}}),
                ("ask", {"reference": ref, "text": "invented"}),
                ("decide", {"reference": ref, "exact_words": "invented"}),
                ("ask", {"reference": {**ref, "option_count": True}}),
                ("decide", {"reference": {**ref, "entry_id": "../escape"}}),
            ]
            for index, (tool, args) in enumerate(malformed):
                reply = await send(
                    message(
                        "modern",
                        index + 1,
                        "tools/call",
                        name=tool,
                        arguments={"request_id": f"bad-{index}", **args},
                    )
                )
                result = reply["result"]
                assert "privatefolder" not in str(result)
                assert result.get("isError") or not json.loads(result["content"][0]["text"])["ok"]
        assert await call("asks") == {"asks": []}
        assert await call("decisions") == {"decisions": []}

        ask = await call("ask", request_id="link-ask", reference={**ref, "option_count": 0})
        dec = await call("decide", request_id="link-decision", reference=ref)
        for row in (dec, ask):
            assert row["locator"] == "https://example.org/privatefolder/entry77"
            assert row["verified"] is False
            assert row["mode"] == "reference"
        assert (await call("asks"))["asks"] == [ask]
        assert (await call("decisions"))["decisions"] == [dec]
        assert (await worker("search", text="entry77"))["hits"] == []
        hits = (await call("search", text="entry77"))["hits"]
        assert {(hit["kind"], hit["excerpt"]) for hit in hits} == {
            ("decision", "entry77"),
            ("ask", "entry77"),
        }
        assert all(hit["mode"] == "reference" and hit["verified"] is False for hit in hits)

        async def goal(decision_id: str) -> bool:
            await call(
                "goal_set",
                request_id=f"goal-{decision_id}",
                name="approval",
                text=f'every issue where state = open satisfies decision "{decision_id}"',
            )
            return (await call("goal", name="approval"))["done"]

        assert not await goal(dec["decision_id"])
        copy = await call(
            "ask", issue=1, comment_id=101, text="null", options=["a", "b"], request_id="copied-ask"
        )
        words = await call(
            "decide",
            who=HUMAN,
            exact_words="[1, 2]",
            where_ref={"kind": "github_comment", "repository": REPO, "issue": 1, "comment_id": 101},
            governs=[f"{REPO}#1"],
            settles=[ask["ask_id"], copy["ask_id"]],
            request_id="copied-decision",
        )
        assert await goal(words["decision_id"])
        assert (await call("decisions", governs=f"{REPO}#1"))["decisions"][0][
            "exact_words"
        ] == "[1, 2]"
        rows = {row["ask_id"]: row for row in (await call("asks"))["asks"]}
        assert rows[copy["ask_id"]]["text"] == "null"
        assert {row["settled_by"] for row in rows.values()} == {words["decision_id"]}
        assert await ask_items(call) == {}

        for name, field, expected in (
            ("decisions", "decision_id", {dec["decision_id"], words["decision_id"]}),
            ("asks", "ask_id", {ask["ask_id"], copy["ask_id"]}),
        ):
            first = await call(name, limit=1)
            token = first["next_after"]
            await worker(name, after=token, error="forbidden")
            await call(name, after="invalid", error="invalid")
            await call(name, after="null", error="invalid")
            await call(name, limit=51, error="invalid")
            final = await call(name, limit=1, after=token)
            assert set(final) == {name}
            assert {first[name][0][field], final[name][0][field]} == expected

        assert await call("decisions", governs=None) == await call("decisions")
        assert await call("decisions", governs="null") == {"decisions": []}
        # The pointer and the chat citation identify exactly the same external entry.
        cited = await call(
            "decide",
            who=HUMAN,
            exact_words="Approved",
            where_ref={"kind": "chat", "ref": dec["locator"]},
            governs=[f"{REPO}#1"],
            settles=[],
            request_id="same-entry",
        )
        history = await call("decisions", limit=1)
        by_id: dict[str, dict[str, Any]] = {}
        while True:
            [record] = history["decisions"]
            assert record["decision_id"] not in by_id
            assert len(by_id) < 3
            by_id[record["decision_id"]] = record
            if "next_after" not in history:
                break
            history = await call("decisions", limit=1, after=history["next_after"])
        assert by_id[dec["decision_id"]] == dec
        approval = by_id[cited["decision_id"]]
        assert approval["where_ref"]["ref"] == dec["locator"]
        assert approval["exact_words"] == "Approved"
        assert await goal(approval["decision_id"])
        # Fresh request so the earlier goal_set receipt cannot mask the result.
        await call(
            "goal_set",
            request_id="pointer-again",
            name="approval",
            text=f'every issue where state = open satisfies decision "{dec["decision_id"]}"',
        )
        assert not (await call("goal", name="approval"))["done"]

        stale: list[str] = []
        for n in range(3):
            reference = {"entry_id": f"later-{n}"}
            if n != 1:
                reference["posted_at"] = "2000-01-01T00:00:00Z"
            row = await call("ask", reference=reference, request_id=f"later-{n}")
            if n != 1:
                stale.append(row["ask_id"])
        first = await call("asks", stale_only=True, limit=1)
        final = await call("asks", stale_only=True, limit=1, after=first["next_after"])
        assert [row["ask_id"] for row in first["asks"] + final["asks"]] == stale
        assert "next_after" not in final
