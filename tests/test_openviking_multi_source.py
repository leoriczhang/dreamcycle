from __future__ import annotations

import base64
import json

from dreamcycle.config import OpenVikingConfig
from dreamcycle.tools.viking import VikingReadTool, VikingSearchTool


def _key(account: str, user: str) -> str:
    def encode(value: str) -> str:
        return base64.b64encode(value.encode()).decode().rstrip("=")

    return f"{encode(account)}.{encode(user)}.secret"


class _Response:
    status_code = 200
    text = ""

    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class _Client:
    def __init__(self, user: str) -> None:
        self.user = user
        self.calls: list[tuple[str, dict]] = []

    def post(self, _path: str, **kwargs):
        self.calls.append(("post", kwargs))
        return _Response(
            {
                "result": {
                    "memories": [
                        {
                            "uri": "viking://user/memories/pattern/x.md",
                            "abstract": self.user,
                        }
                    ],
                    "resources": [],
                    "skills": [],
                    "total": 1,
                }
            }
        )

    def get(self, _path: str, **kwargs):
        self.calls.append(("get", kwargs))
        return _Response({"result": f"content-from-{self.user}"})


def test_team_target_and_personal_sources_are_separate() -> None:
    team_key = _key("acct", "team")
    alice_key = _key("acct", "alice")
    config = OpenVikingConfig(
        OPENVIKING_API_KEY=team_key,
        OPENVIKING_SOURCE_API_KEYS=json.dumps([alice_key, team_key]),
    )

    assert config.account == "acct"
    assert config.agent_id == "team"
    assert config.source_api_keys == [alice_key]


def test_search_and_read_route_through_each_personal_client() -> None:
    team = _Client("team")
    alice = _Client("alice")
    search = VikingSearchTool(team, source_clients=[alice])

    result = search.execute(query="workflow", scope="all", limit=10)

    assert result.success is True
    assert len(team.calls) == len(alice.calls) == 1
    items = json.loads(result.output)
    alice_item = next(item for item in items if item["source_user"] == "alice")
    assert alice_item["uri"].startswith("viking://user/alice/")

    read = VikingReadTool(team, source_clients=[alice])
    read_result = read.execute(uri=alice_item["uri"])
    assert read_result.success is True
    assert read_result.output == "content-from-alice"
