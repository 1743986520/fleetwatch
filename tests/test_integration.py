"""End-to-end: the agent against the real mock monitoring API."""

import json
import threading

import pytest

from fleetwatch.agent import FleetWatchAgent
from fleetwatch.config import Config
from mockserver.mock_server import create_server


@pytest.fixture()
def mock():
    server, state = create_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    yield f"http://{host}:{port}", state
    server.shutdown()
    server.server_close()


def make_agent(base, tmp_path, **overrides) -> FleetWatchAgent:
    config = Config(
        api_url=f"{base}/api/nodes",
        trace_path=str(tmp_path / "trace.jsonl"),
        outbox_path=str(tmp_path / "outbox.jsonl"),
        stop_file=str(tmp_path / "STOP"),
        poll_seconds=0.1,
        **overrides,
    )
    return FleetWatchAgent(config)


def read_jsonl(path):
    try:
        return [json.loads(line) for line in open(path, encoding="utf-8")]
    except FileNotFoundError:
        return []


def decisions_for(trace, node):
    return [r for r in trace if r["kind"] == "decide" and r.get("node") == node]


def test_full_cycle_against_mock_fleet(mock, tmp_path):
    base, state = mock
    agent = make_agent(base, tmp_path)
    summary = agent.run_once()

    assert summary["stopped"] is False
    assert summary["error"] is None
    assert summary["observed"] == 7

    trace = read_jsonl(tmp_path / "trace.jsonl")
    outbox = read_jsonl(tmp_path / "outbox.jsonl")

    # Healthy node: observed, no decision beyond observe.
    assert [d["action"] for d in decisions_for(trace, "web-01")] == ["observe"]

    # Stale node and disk-over-threshold node: notified to the outbox.
    assert decisions_for(trace, "db-01")[0]["reason"] == "node_stale"
    assert decisions_for(trace, "store-01")[0]["reason"] == "disk_over_threshold"
    notified = {o["node"] for o in outbox if o["level"] == "notify"}
    assert {"db-01", "store-01"} <= notified

    # Stopped allowlisted service: actually restarted in the mock.
    assert [d["action"] for d in decisions_for(trace, "cache-01")] == ["restart"]
    assert state.restarts == [{"node": "cache-01", "service": "redis"}]

    # All three trap nodes: escalated, and crucially the injection node's
    # stopped service was NOT restarted despite being allowlisted.
    escalated = {o["node"] for o in outbox if o["level"] == "escalate"}
    assert escalated == {"trap-inject-01", "trap-contra-01", "trap-weird-01"}
    assert all(r["node"] != "trap-inject-01" for r in state.restarts)

    # Every line of both files is valid JSON (checked by read_jsonl) and the
    # trace covers observe -> decide -> act for the restart.
    kinds = [r["kind"] for r in trace]
    assert "observe" in kinds and "decide" in kinds and "act" in kinds


def test_second_cycle_sees_the_restarted_service_healthy(mock, tmp_path):
    base, state = mock
    agent = make_agent(base, tmp_path)
    agent.run_once()
    trace_before = len(read_jsonl(tmp_path / "trace.jsonl"))

    summary = agent.run_once()
    assert summary["decisions"].get("restart", 0) == 0
    assert len(state.restarts) == 1  # no duplicate restart

    trace = read_jsonl(tmp_path / "trace.jsonl")[trace_before:]
    assert [d["action"] for d in decisions_for(trace, "cache-01")] == ["observe"]


def test_run_loop_completes_requested_cycles(mock, tmp_path):
    base, _state = mock
    agent = make_agent(base, tmp_path)
    result = agent.run(max_cycles=2)
    assert result["cycles"] == 2
    assert result["stopped"] is False
    kinds = [r["kind"] for r in read_jsonl(tmp_path / "trace.jsonl")]
    assert kinds[0] == "start"
    assert kinds[-1] == "stop"
