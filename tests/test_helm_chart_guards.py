"""The chart keeps one bad project from taking the others down, and renders only lists the server accepts."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import yaml

from plotroom.adapters.mcp import build_app
from plotroom.app.config import ConfigError, load_config
from plotroom.core.ledger import Ledger
from plotroom.core.roles import role_family
from test_helm_project_secrets import config, pod, render, resources

HELM = shutil.which("helm")
CHART = Path(__file__).resolve().parents[1] / "deploy" / "helm"
pytestmark = pytest.mark.skipif(HELM is None, reason="Helm is required to render the chart")


async def _refuse(_token: str) -> None:
    return None


async def test_one_unavailable_project_does_not_fail_the_charts_readiness_probe(
    tmp_path: Path,
) -> None:
    rendered = resources(render(tmp_path, {"projects": ["alpha", "beta"]}))
    probe = pod(rendered["Deployment"])["containers"][0]["readinessProbe"]["httpGet"]
    host = {header["name"]: header["value"] for header in probe["httpHeaders"]}["Host"]
    # "beta" failed to open (a corrupt file, say); "alpha" serves normally.
    ledgers = cast("dict[str, Ledger]", {"alpha": object()})
    app = build_app(("alpha", "beta"), [host], ledgers=ledgers, authenticate=cast("Any", _refuse))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=f"http://{host}") as http:
        assert (await http.get("/readyz/alpha")).status_code == 200
        assert (await http.get("/readyz/beta")).status_code == 503
        response = await http.get(probe["path"])
    assert response.status_code == 200, (
        f"the chart probes {probe['path']}, which takes the only Service backend out of "
        "rotation while alpha still serves"
    )


def _render_config(tmp_path: Path, projects: list[str] | None) -> subprocess.CompletedProcess[str]:
    assert HELM is not None
    values_file = tmp_path / "values.json"
    values_file.write_text(json.dumps({"projects": projects}), encoding="utf-8")
    return subprocess.run(
        [HELM, "template", "fixture", str(CHART), "-f", str(values_file)],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )


@pytest.mark.parametrize(
    "projects",
    [["fixture", "fixture"], [], ["Fixture"], None],
    ids=["duplicate", "empty", "uppercase", "null"],
)
def test_the_chart_never_renders_a_project_list_the_server_refuses(
    tmp_path: Path, projects: list[str] | None
) -> None:
    result = _render_config(tmp_path, projects)
    if result.returncode != 0:
        # Refusing at render time is acceptable, as long as it is about the project list.
        assert "projects" in result.stderr, result.stderr
        return
    documents = cast("list[dict[str, Any]]", list(yaml.safe_load_all(result.stdout)))
    [config_map] = [doc for doc in documents if doc["kind"] == "ConfigMap"]
    rendered = tmp_path / "plotroom.toml"
    rendered.write_text(config_map["data"]["plotroom.toml"], encoding="utf-8")
    try:
        load_config(rendered, {})
    except ConfigError as exc:
        pytest.fail(f"helm rendered projects={projects!r}, which the server refuses: {exc}")


def _bridge(**workers: str) -> dict[str, Any]:
    return {"projects": {"alpha": {"board": "fixture", "workers": workers}}}


@pytest.mark.parametrize(
    ("values", "workers"),
    [
        ({"sharedWorkers": {"beta": ["agent"]}}, {"beta": {"agent": {"shared": True}}}),
        (
            # Bridged, shared, and both: one table each, since TOML refuses a second one.
            {
                "bridge": _bridge(relay="peer-1", both="peer-2"),
                "sharedWorkers": {"alpha": ["only", "both"], "beta": ["agent", "a_2-b"]},
            },
            {
                "alpha": {
                    "relay": {"switchboard_address": "peer-1"},
                    "both": {"switchboard_address": "peer-2", "shared": True},
                    "only": {"shared": True},
                },
                "beta": {"agent": {"shared": True}, "a_2-b": {"shared": True}},
            },
        ),
        ({"bridge": {"projects": {"alpha": {"board": "fixture"}}}}, {}),
        ({"sharedWorkers": {"alpha": []}}, {}),
        ({"sharedWorkers": None}, {}),
    ],
    ids=["no-bridge", "bridge", "no-workers", "empty", "null"],
)
def test_the_chart_declares_shared_workers_the_daemon_loads(
    tmp_path: Path, values: dict[str, Any], workers: dict[str, Any]
) -> None:
    rendered = resources(render(tmp_path, {"projects": ["alpha", "beta"], **values}))["ConfigMap"]
    projects = config(rendered)["projects"]
    assert {name: held["workers"] for name, held in projects.items() if "workers" in held} == (
        workers
    )
    file = tmp_path / "plotroom.toml"
    file.write_text(rendered["data"]["plotroom.toml"], encoding="utf-8")
    loaded = load_config(file, {})
    for project in ("alpha", "beta"):
        held = workers.get(project, {})
        assert loaded.workers[project] == set(held)
        assert loaded.shared_workers[project] == {
            name for name, settings in held.items() if settings.get("shared")
        }


def test_bridge_workers_render_as_they_did_before_shared_workers(tmp_path: Path) -> None:
    """The text itself: a change in it restarts the server pod on the next upgrade."""
    values = {"projects": ["alpha", "beta"], "bridge": _bridge(two="peer-2", one="peer-1")}
    text = resources(render(tmp_path, values))["ConfigMap"]["data"]["plotroom.toml"]
    assert text[text.index("[projects") :] == (
        '[projects."alpha"]\n'
        '[projects."alpha".switchboard]\n'
        'board = "fixture"\n'
        "via_bridge = true\n"
        '[projects."alpha".workers."one"]\n'
        'switchboard_address = "peer-1"\n'
        '[projects."alpha".workers."two"]\n'
        'switchboard_address = "peer-2"\n'
        '[projects."beta"]\n'
    )


@pytest.mark.parametrize(
    ("shared", "message"),
    [
        ({"gamma": ["agent"]}, 'sharedWorkers project "gamma" must also appear in projects'),
        ({"alpha": ["Agent"]}, "sharedWorkers.alpha.0.*(?i:does not match pattern)"),
        ({"alpha": ["agent-"]}, "sharedWorkers.alpha.0.*(?i:does not match pattern)"),
        ({"alpha": ["worker:agent"]}, "sharedWorkers.alpha.0.*(?i:does not match pattern)"),
        ({"alpha": [""]}, "sharedWorkers.alpha.0.*(?i:does not match pattern)"),
        ({"alpha": ["agent", "agent"]}, "sharedWorkers.alpha.*(equal|unique)"),
        ({"alpha": [7]}, "sharedWorkers.alpha.0.*string"),
        ({"alpha": "agent"}, "sharedWorkers.alpha.*array"),
        ({"alpha": {"agent": True}}, "sharedWorkers.alpha.*array"),
        (["agent"], "sharedWorkers.*object"),
    ],
)
def test_a_shared_worker_the_daemon_would_refuse_fails_render(
    tmp_path: Path, shared: Any, message: str
) -> None:
    """Loose on the wording, which belongs to the installed Helm's schema validator."""
    result = render(tmp_path, {"projects": ["alpha"], "sharedWorkers": shared})
    assert result.returncode != 0
    assert re.search(message, result.stderr), result.stderr


def test_the_chart_accepts_the_worker_names_the_daemon_does() -> None:
    schema = json.loads((CHART / "values.schema.json").read_text(encoding="utf-8"))
    names = schema["properties"]["sharedWorkers"]["additionalProperties"]["items"]["pattern"]
    for name in ("a", "7", "a-b", "a_b", "a--b", "a" * 80, "-a", "a-", "_a", "a_", "A", "a.b", ""):
        try:
            role_family(f"worker:{name}")
        except ValueError:
            accepted = False
        else:
            accepted = True
        assert (re.search(names, name) is not None) is accepted, name
