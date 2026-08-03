"""P0 action-space tools: atomic merge, batch read, and shared blackboard."""

from __future__ import annotations

import base64
import json

from dreamcycle.blackboard import Blackboard
from dreamcycle.config import OpenVikingConfig
from dreamcycle.tools.blackboard_tool import BlackboardTool
from dreamcycle.tools.viking import (
    VikingHTTPClient,
    VikingMergeTool,
    VikingReadManyTool,
)


def _key(account: str, user: str) -> str:
    enc = lambda v: base64.b64encode(v.encode()).decode().rstrip("=")
    return f"{enc(account)}.{enc(user)}.secret"


class _Resp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text

    def json(self):
        return self._payload


class _ScriptedClient(VikingHTTPClient):
    """VikingHTTPClient wired to canned responses; records write/mv calls."""

    def __init__(self, user="team", *, write_status=200, mv_status=200, read_payload="body"):
        cfg = OpenVikingConfig(OPENVIKING_API_KEY=_key("acct", user))
        super().__init__(cfg)
        self._write_status = write_status
        self._mv_status = mv_status
        self._read_payload = read_payload
        self.writes = []
        self.moves = []

    def get(self, path, **kwargs):
        if "/content/read" in path:
            return _Resp(200, {"result": self._read_payload})
        return _Resp(200, {"result": []})

    def post(self, path, **kwargs):
        body = kwargs.get("json", {})
        if "/content/write" in path:
            self.writes.append(body)
            return _Resp(self._write_status, text="write-fail")
        if "/fs/mv" in path:
            self.moves.append(body)
            return _Resp(self._mv_status, text="mv-fail")
        return _Resp(404)


def test_merge_writes_survivor_then_archives_sources() -> None:
    client = _ScriptedClient()
    bb = Blackboard()
    tool = VikingMergeTool(client, blackboard=bb)
    target = "viking://user/memories/pattern/keep.md"
    sources = [
        "viking://user/memories/pattern/dup1.md",
        "viking://user/memories/pattern/dup2.md",
        target,  # survivor listed as a source must be skipped, never archived
    ]

    res = tool.execute(target_uri=target, content="merged body", source_uris=sources, reason="dedupe")

    assert res.success is True
    assert len(client.writes) == 1 and client.writes[0]["uri"] == target
    moved_from = [m["from_uri"] for m in client.moves]
    assert moved_from == sources[:2]  # survivor skipped
    # Blackboard records both merged sources so later jobs skip them.
    assert bb.is_processed(sources[0]) and bb.is_processed(sources[1])
    assert not bb.is_processed(target)


def test_merge_aborts_when_survivor_write_fails() -> None:
    client = _ScriptedClient(write_status=500)
    tool = VikingMergeTool(client)
    res = tool.execute(
        target_uri="viking://user/memories/pattern/keep.md",
        content="x",
        source_uris=["viking://user/memories/pattern/dup.md"],
    )
    assert res.success is False
    assert client.moves == []  # nothing archived when survivor write failed


def test_merge_rejects_source_outside_memory_space() -> None:
    client = _ScriptedClient()
    tool = VikingMergeTool(client)
    res = tool.execute(
        target_uri="viking://user/memories/pattern/keep.md",
        content="x",
        source_uris=["viking://user/skills/other.md"],  # not memory space
    )
    assert res.success is False
    assert client.writes == []  # rejected before any write


def test_read_many_batches_and_reports_partial() -> None:
    client = _ScriptedClient(read_payload="doc-body")
    tool = VikingReadManyTool(client)
    uris = [
        "viking://user/memories/pattern/a.md",
        "viking://user/skills/forbidden.md",  # outside readable space -> per-uri failure
    ]
    res = tool.execute(uris=uris)
    docs = json.loads(res.output)
    assert docs[uris[0]]["success"] is True
    assert docs[uris[1]]["success"] is False
    assert res.metadata["read"] == 1


def test_blackboard_shares_facts_and_processed_across_jobs() -> None:
    bb = Blackboard()
    tool = BlackboardTool(bb)

    tool.execute(action="record_fact", topic="members", value="alice - PM")
    tool.execute(action="mark_processed", uri="viking://user/memories/pattern/x.md", note="archived")

    recalled = json.loads(tool.execute(action="recall").output)
    assert "alice - PM" in recalled["facts"]["members"]
    assert "viking://user/memories/pattern/x.md" in recalled["processed"]
