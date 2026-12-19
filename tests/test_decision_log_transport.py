"""Authenticated reference and full-copy variants through HTTP and stdio."""

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import write_config
from patience import hang_guard
from plotroom.app.config import ConfigError, load_config
from test_epic3_e2e import REPO, LocalPlotroom, tools
from test_epic3_e2e import local_plotroom as local_plotroom
from test_epic7_e2e import HUMAN, RECENT, ask_items, comment, issue, observe_github
from test_epic7_e2e import queue_plotroom as queue_plotroom
from test_transport_contract import connection, message


def test_invalid_config_does_not_echo_destination(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    with config.open("a", encoding="utf-8") as file:
        file.write('decision_log = "https://secret.example/../{entry_id}"\n')
    with pytest.raises(ConfigError, match="decision_log") as exc:
        load_config(config, {})
    assert "secret.example" not in str(exc.value)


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
        assert {
            (hit["kind"], hit["excerpt"]) for hit in (await call("search", text="entry77"))["hits"]
        } == {("decision", "entry77"), ("ask", "entry77")}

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
