"""An ACP editor survives a gateway restart: real websockets, the real GatewayClient, two owners."""
import asyncio
from contextlib import asynccontextmanager
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import acp
import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

import acp_adapter.gateway_server as server
from acp_adapter.gateway_server import GatewayACPAgent
from hermes_cli.gateway_client import GatewayClient


class Owner:
    """One gateway instance: answers the canonical RPCs ACP uses and records them."""

    def __init__(self, profile_id, epoch, *, die_on_submit=None):
        self.profile_id, self.epoch, self.die_on_submit = profile_id, epoch, die_on_submit
        self.calls, self.configs = [], []
        self.server = None

    async def handler(self, ws):
        async for raw in ws:
            frame = json.loads(raw)
            method, params = frame["method"], frame["params"]
            self.calls.append(method)
            if method == "config.set":
                self.configs.append(params)
            if method == "prompt.submit" and self.die_on_submit == "before_ack":
                await ws.close()  # the owner dies with the submit in flight
                return
            result = {"profile_id": self.profile_id} if method == "runtime.describe" else {}
            if method == "session.resume":
                result = {"session_id": params["session_id"], "messages": [], "pending": [], "prompts": [],
                          "replay_epoch": self.epoch, "last_sequence": 0}
            if method == "prompt.submit":
                result = {"admission_id": f"{self.epoch}-{params['input_id']}"}
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": frame["id"], "result": result}))
            if method == "prompt.submit" and self.die_on_submit == "after_ack":
                await ws.close()
                return
            if method == "prompt.submit":
                await ws.send(json.dumps({"jsonrpc": "2.0", "method": "event", "params": {
                    "session_id": params["session_id"], "type": "message.complete", "replay_epoch": self.epoch,
                    "seq": 1, "admission_id": result["admission_id"],
                    "payload": {"outcome": "completed", "text": "AFTER-RESTART"}}}))

    @property
    def url(self):
        return f"ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"


@pytest.mark.asyncio
@pytest.mark.parametrize("die", ["before_ack", "after_ack"])
async def test_editor_reconnects_to_a_restarted_gateway_without_resending(monkeypatch, die):
    agent = GatewayACPAgent()
    agent._conn = AsyncMock()
    home = str(agent._home)
    owners = [Owner(home, "first", die_on_submit=die), Owner(home, "second")]
    for owner in owners:
        owner.server = await serve(owner.handler, "127.0.0.1", 0)
    order = iter(owners)

    @asynccontextmanager
    async def connect_gateway():
        async with connect(next(order).url) as ws:
            async with GatewayClient(ws) as client:
                yield client

    monkeypatch.setattr(server, "connect_gateway", connect_gateway)
    try:
        await agent.load_session(cwd="/", session_id="s")
        # The in-flight turn's outcome is unknown: reported, never silently resubmitted.
        with pytest.raises(Exception, match="outcome is unknown"):
            await asyncio.wait_for(agent.prompt([acp.text_block("in flight")], "s"), 5)
        response = await asyncio.wait_for(agent.prompt([acp.text_block("after restart")], "s"), 5)
        assert response.stop_reason == "end_turn"
        assert agent._failure is None
        # The replacement was re-verified and re-subscribed before the new submit, and asked again
        # for the session's live reasoning: a restarted owner's live session starts without that
        # flag (ACP-4). The lost input was submitted to the first owner only.
        assert owners[1].calls == ["runtime.describe", "session.resume", "config.set", "prompt.submit"]
        assert owners[1].configs == [{"session_id": "s", "key": "show_reasoning", "value": "1"}]
        assert owners[0].calls.count("prompt.submit") == 1
        assert agent._snapshots["s"]["replay_epoch"] == "second"
        texts = [call.kwargs["update"].content.text for call in agent._conn.session_update.await_args_list
                 if call.kwargs["update"].session_update == "agent_message_chunk"]
        assert texts.count("AFTER-RESTART") == 1
    finally:
        await agent.aclose()
        for owner in owners:
            owner.server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["reconnect", "gap"])
async def test_a_recovered_snapshot_repaints_the_sessions_edit_mode(path):
    """ACP-7: a reconnect or replay gap adopts a fresh snapshot and skips the events before it, so the
    snapshot's own edit policy is what the editor is shown (owner Don't Ask is never left as Default)."""
    agent = GatewayACPAgent()
    agent._conn = AsyncMock()
    agent._snapshots["s"] = {"pending": [], "replay_epoch": "old", "last_sequence": 0}
    agent._modes["s"] = "default"
    snapshot = {"session_id": "s", "pending": [], "prompts": [], "replay_epoch": "new", "last_sequence": 99,
                "info": {"edit_approval_policy": "session"}}

    async def rpc(method, **kwargs):
        assert method in {"session.resume", "config.set"}, method
        return snapshot if method == "session.resume" else {}

    agent._gateway = type("Gateway", (), {"rpc": staticmethod(rpc)})()
    try:
        if path == "reconnect":
            await agent._reattach(agent._gateway)
        else:
            await agent._gap_guard("session.replay_gap", "s", None)
        modes = [call.kwargs["update"].current_mode_id for call in agent._conn.session_update.await_args_list
                 if call.kwargs["update"].session_update == "current_mode_update"]
        assert agent._modes["s"] == "dont_ask" and modes == ["dont_ask"]
    finally:
        for task in agent._background:
            task.cancel()


@pytest.mark.asyncio
async def test_transport_loss_is_logged_at_warning_and_fails_waiters(caplog):
    """#169735: a dead transport must name itself in default (INFO) logs, not only at DEBUG."""
    agent = GatewayACPAgent()
    agent._gateway = SimpleNamespace(events=asyncio.Queue())
    loss = ConnectionError("socket closed")
    agent._gateway.events.put_nowait(loss)
    with caplog.at_level(logging.WARNING, logger="acp_adapter.gateway_server"):
        await agent._events()
    assert agent._failure is loss
    (record,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "transport" in record.getMessage() and record.exc_info[1] is loss


@pytest.mark.asyncio
async def test_projection_failure_is_logged_at_warning_as_projection(caplog):
    """#169735: a projection bug must not read as a gateway disconnect in the logs."""
    agent = GatewayACPAgent()
    agent._gateway = SimpleNamespace(events=asyncio.Queue())
    agent._snapshots["s"] = {"pending": [], "replay_epoch": "e", "last_sequence": 0}
    boom = RuntimeError("projection boom")

    async def fail_projection(event):
        raise boom

    agent._project = fail_projection
    agent._gateway.events.put_nowait({"params": {
        "session_id": "s", "type": "message.delta", "replay_epoch": "e", "seq": 1, "payload": {}}})
    with caplog.at_level(logging.WARNING, logger="acp_adapter.gateway_server"):
        await agent._events()
    assert agent._failure is boom
    (record,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "projection" in record.getMessage() and "transport" not in record.getMessage()
    assert record.exc_info[1] is boom


@pytest.mark.asyncio
async def test_teardown_of_a_closed_transport_without_a_failure_logs_a_warning(caplog):
    """#169735: teardown that synthesizes "Gateway disconnected" says so at WARNING, once."""
    agent = GatewayACPAgent()
    reader = asyncio.get_running_loop().create_future()
    reader.set_result(None)
    agent._gateway = SimpleNamespace(reader=reader)
    with caplog.at_level(logging.WARNING, logger="acp_adapter.gateway_server"):
        await agent._teardown()
    assert "Gateway disconnected" in str(agent._lost_failure)
    (record,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "transport closed" in record.getMessage()
